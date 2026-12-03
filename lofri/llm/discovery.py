"""Live model discovery + on-disk cache (vendor ``/models`` endpoints)."""

from __future__ import annotations

import ipaddress
import json
import os
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from lofri.errors import ConfigError
from lofri.llm.registry import ResolvedConfig

CACHE_TTL_S = 24 * 60 * 60


@dataclass(frozen=True)
class ModelCatalog:
    models: tuple[str, ...] = ()
    free_models: tuple[str, ...] = ()
    non_tool_models: tuple[str, ...] = ()


def _cache_path(home: Path, provider: str) -> Path:
    return home / "models" / f"{provider}.json"


def _infer_free(model_id: str) -> bool:
    return model_id.lower().endswith("-free")


def load_cached_catalog(
    home: Path, provider: str, ttl_s: int = CACHE_TTL_S
) -> ModelCatalog | None:
    path = _cache_path(home, provider)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    try:
        fetched_at = float(data.get("fetched_at", 0))
    except (TypeError, ValueError):
        return None
    if time.time() - fetched_at > ttl_s:
        return None
    raw_models = data.get("models")
    if not isinstance(raw_models, list):
        return None
    models = tuple(sorted({str(item) for item in raw_models if isinstance(item, str)}))
    raw_free = data.get("free_models")
    free = (
        {str(item) for item in raw_free if isinstance(item, str)}
        if isinstance(raw_free, list)
        else {item for item in models if _infer_free(item)}
    )
    raw_non_tool = data.get("non_tool_models")
    non_tool = (
        {str(item) for item in raw_non_tool if isinstance(item, str)}
        if isinstance(raw_non_tool, list)
        else set()
    )
    return ModelCatalog(
        models=models,
        free_models=tuple(sorted(free & set(models))),
        non_tool_models=tuple(sorted(non_tool & set(models))),
    )


def load_cached(home: Path, provider: str, ttl_s: int = CACHE_TTL_S) -> list[str] | None:
    catalog = load_cached_catalog(home, provider, ttl_s)
    return list(catalog.models) if catalog is not None else None


def save_cache(
    home: Path,
    provider: str,
    models: Sequence[str],
    *,
    free_models: Sequence[str] = (),
    non_tool_models: Sequence[str] = (),
) -> Path:
    path = _cache_path(home, provider)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "fetched_at": time.time(),
        "models": list(models),
        "free_models": sorted(set(free_models)),
        "non_tool_models": sorted(set(non_tool_models)),
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _bypass_proxy(host: str, raw: str) -> bool:
    for token in raw.replace(";", ",").split(","):
        entry = token.strip().lower()
        if not entry:
            continue
        if entry == "*":
            return True
        if entry.startswith("."):
            if host.endswith(entry):
                return True
        elif host == entry or host.endswith(f".{entry}"):
            return True
    return False


def _is_local(host: str) -> bool:
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_private or ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _new_http_client(base_url: str, timeout_s: float) -> httpx.Client:
    host = (urlparse(base_url).hostname or "").lower()
    no_proxy = os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or ""
    if _is_local(host) or _bypass_proxy(host, no_proxy):
        return httpx.Client(timeout=timeout_s, trust_env=False)
    proxy = (
        os.environ.get("HTTPS_PROXY")
        or os.environ.get("https_proxy")
        or os.environ.get("HTTP_PROXY")
        or os.environ.get("http_proxy")
        or os.environ.get("ALL_PROXY")
    )
    if proxy:
        return httpx.Client(timeout=timeout_s, trust_env=False, proxy=proxy)
    return httpx.Client(timeout=timeout_s, trust_env=False)


def _tools_disabled(item: dict[str, Any]) -> bool:
    capabilities = item.get("capabilities")
    return isinstance(capabilities, dict) and capabilities.get("tools") is False


def _zero_price(item: dict[str, Any], model_id: str) -> bool:
    cost = item.get("cost")
    text = cost.get("text") if isinstance(cost, dict) else None
    input_price = text.get("input") if isinstance(text, dict) else None
    output_price = text.get("output") if isinstance(text, dict) else None
    input_value = input_price.get("price") if isinstance(input_price, dict) else None
    output_value = output_price.get("price") if isinstance(output_price, dict) else None
    if input_value is not None and output_value is not None:
        try:
            return float(input_value) == 0.0 and float(output_value) == 0.0
        except (TypeError, ValueError):
            return False
    return _infer_free(model_id)


def fetch_catalog(
    resolved: ResolvedConfig,
    *,
    timeout_s: float = 15.0,
    client: httpx.Client | None = None,
) -> ModelCatalog:
    """Ask an OpenAI-compatible or Anthropic endpoint for its model catalog."""
    base = (resolved.base_url or "").rstrip("/")
    if not base:
        raise ConfigError(f"provider {resolved.provider} has no base_url for discovery")
    headers: dict[str, str] = dict(resolved.headers)
    if resolved.protocol == "anthropic":
        url = f"{base}/v1/models"
        headers["x-api-key"] = resolved.api_key or ""
        headers["anthropic-version"] = "2023-06-01"
    elif resolved.protocol == "azure":
        raise ConfigError(
            "Azure OpenAI does not expose a model catalog; use the deployment name directly"
        )
    else:
        url = f"{base}/models"
        if resolved.api_key:
            headers["Authorization"] = f"Bearer {resolved.api_key}"
    if resolved.session_header:
        headers["x-opencode-session"] = str(uuid.uuid4())

    owns_client = client is None
    http = client or _new_http_client(base, timeout_s)
    try:
        response = http.get(url, headers=headers)
        response.raise_for_status()
        payload: Any = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ConfigError(f"model discovery failed for {resolved.provider}: {exc}") from exc
    finally:
        if owns_client:
            http.close()

    if not isinstance(payload, dict):
        raise ConfigError(f"model discovery returned an invalid catalog for {resolved.provider}")
    items = payload.get("data") or payload.get("models") or []
    if not isinstance(items, list):
        raise ConfigError(f"model discovery returned an invalid catalog for {resolved.provider}")
    ids: set[str] = set()
    free: set[str] = set()
    non_tool: set[str] = set()
    for item in items:
        if isinstance(item, dict):
            model_id = item.get("id") or item.get("name")
            if model_id:
                model_id = str(model_id)
                ids.add(model_id)
                if _zero_price(item, model_id):
                    free.add(model_id)
                if _tools_disabled(item):
                    non_tool.add(model_id)
        elif isinstance(item, str):
            ids.add(item)
            if _infer_free(item):
                free.add(item)
    if not ids:
        raise ConfigError(f"model discovery returned no models for {resolved.provider}")
    return ModelCatalog(
        models=tuple(sorted(ids)),
        free_models=tuple(sorted(free & ids)),
        non_tool_models=tuple(sorted(non_tool & ids)),
    )


def fetch_models(
    resolved: ResolvedConfig,
    *,
    timeout_s: float = 15.0,
    client: httpx.Client | None = None,
) -> list[str]:
    return list(fetch_catalog(resolved, timeout_s=timeout_s, client=client).models)


def discover_catalog(
    resolved: ResolvedConfig,
    home: Path,
    *,
    refresh: bool = False,
    timeout_s: float = 15.0,
    client: httpx.Client | None = None,
) -> tuple[ModelCatalog, str]:
    if not refresh:
        cached = load_cached_catalog(home, resolved.provider)
        if cached is not None:
            return cached, "cache"
    catalog = fetch_catalog(resolved, timeout_s=timeout_s, client=client)
    save_cache(
        home,
        resolved.provider,
        catalog.models,
        free_models=catalog.free_models,
        non_tool_models=catalog.non_tool_models,
    )
    return catalog, "live"
