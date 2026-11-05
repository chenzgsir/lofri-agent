"""Live model discovery + on-disk cache (vendor ``/models`` endpoints)."""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

from lofri.errors import ConfigError
from lofri.llm.registry import ResolvedConfig

CACHE_TTL_S = 24 * 60 * 60


def _cache_path(home: Path, provider: str) -> Path:
    return home / "models" / f"{provider}.json"


def load_cached(home: Path, provider: str, ttl_s: int = CACHE_TTL_S) -> list[str] | None:
    path = _cache_path(home, provider)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    fetched_at = float(data.get("fetched_at", 0))
    if time.time() - fetched_at > ttl_s:
        return None
    models = data.get("models")
    return [str(item) for item in models] if isinstance(models, list) else None


def save_cache(home: Path, provider: str, models: list[str]) -> Path:
    path = _cache_path(home, provider)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"fetched_at": time.time(), "models": models}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def fetch_models(
    resolved: ResolvedConfig,
    *,
    timeout_s: float = 15.0,
    client: httpx.Client | None = None,
) -> list[str]:
    """Ask an OpenAI-compatible or Anthropic endpoint for its model list."""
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
    http = client or httpx.Client(timeout=timeout_s)
    try:
        response = http.get(url, headers=headers)
        response.raise_for_status()
        payload: Any = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ConfigError(f"model discovery failed for {resolved.provider}: {exc}") from exc
    finally:
        if owns_client:
            http.close()

    items = payload.get("data") or payload.get("models") or []
    ids: set[str] = set()
    for item in items:
        if isinstance(item, dict):
            model_id = item.get("id") or item.get("name")
            if model_id:
                ids.add(str(model_id))
        elif isinstance(item, str):
            ids.add(item)
    if not ids:
        raise ConfigError(f"model discovery returned no models for {resolved.provider}")
    return sorted(ids)
