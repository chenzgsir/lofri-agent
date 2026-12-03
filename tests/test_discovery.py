from __future__ import annotations

import json
import time
from pathlib import Path

import httpx
import pytest

from lofri.llm.discovery import (
    ModelCatalog,
    _new_http_client,
    discover_catalog,
    fetch_catalog,
    fetch_models,
    load_cached,
    load_cached_catalog,
    save_cache,
)
from lofri.llm.registry import ResolvedConfig


def _resolved(**overrides: object) -> ResolvedConfig:
    values: dict[str, object] = {
        "provider": "deepseek",
        "label": "DeepSeek",
        "protocol": "openai",
        "model": "deepseek-chat",
        "base_url": "https://api.test/v1",
        "api_key": "k",
    }
    values.update(overrides)
    return ResolvedConfig(**values)  # type: ignore[arg-type]


def test_fetch_openai_compatible_models() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://api.test/v1/models"
        assert request.headers["authorization"] == "Bearer k"
        return httpx.Response(200, json={"data": [{"id": "b"}, {"id": "a"}]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert fetch_models(_resolved(), client=client) == ["a", "b"]


def test_fetch_anthropic_models_uses_native_headers() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://api.anthropic.test/v1/models"
        assert request.headers["x-api-key"] == "k"
        assert request.headers["anthropic-version"] == "2023-06-01"
        return httpx.Response(200, json={"data": [{"id": "claude-x"}]})

    resolved = ResolvedConfig(
        provider="anthropic",
        label="Anthropic",
        protocol="anthropic",
        model="claude-x",
        base_url="https://api.anthropic.test",
        api_key="k",
    )
    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert fetch_models(resolved, client=client) == ["claude-x"]


def test_model_cache_roundtrip(tmp_path: Path) -> None:
    save_cache(
        tmp_path,
        "deepseek",
        ["m1", "m2"],
        free_models=["m2"],
        non_tool_models=["m1"],
    )
    assert load_cached(tmp_path, "deepseek") == ["m1", "m2"]
    assert load_cached_catalog(tmp_path, "deepseek") == ModelCatalog(
        models=("m1", "m2"), free_models=("m2",), non_tool_models=("m1",)
    )
    assert load_cached(tmp_path, "missing") is None


def test_fetch_catalog_marks_only_zero_price_models_free() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": "hungerg-free",
                        "cost": {
                            "text": {
                                "input": {"price": 0},
                                "output": {"price": 0},
                            }
                        },
                    },
                    {
                        "id": "paid",
                        "capabilities": {"tools": False},
                        "cost": {
                            "text": {
                                "input": {"price": 0},
                                "output": {"price": 1},
                            }
                        },
                    },
                    {"id": "named-free"},
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    catalog = fetch_catalog(_resolved(), client=client)
    assert catalog.models == ("hungerg-free", "named-free", "paid")
    assert catalog.free_models == ("hungerg-free", "named-free")
    assert catalog.non_tool_models == ("paid",)


def test_legacy_cache_infers_free_suffix(tmp_path: Path) -> None:
    path = tmp_path / "models" / "deepseek.json"
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps({"fetched_at": time.time(), "models": ["legacy-free", "paid"]}),
        encoding="utf-8",
    )
    assert load_cached_catalog(tmp_path, "deepseek") == ModelCatalog(
        models=("legacy-free", "paid"), free_models=("legacy-free",)
    )


def test_discover_catalog_auto_refreshes_missing_and_stale_cache(tmp_path: Path) -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"data": [{"id": f"m{calls}"}]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    first, source = discover_catalog(_resolved(), tmp_path, client=client)
    assert first.models == ("m1",)
    assert source == "live"

    cached, source = discover_catalog(_resolved(), tmp_path, client=client)
    assert cached.models == ("m1",)
    assert source == "cache"
    assert calls == 1

    path = tmp_path / "models" / "deepseek.json"
    path.write_text(
        json.dumps({"fetched_at": 0, "models": ["stale"]}), encoding="utf-8"
    )
    refreshed, source = discover_catalog(_resolved(), tmp_path, client=client)
    assert refreshed.models == ("m2",)
    assert source == "live"
    assert calls == 2


def test_malformed_no_proxy_does_not_break_client_creation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NO_PROXY", "localhost,::1,[::1]")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")
    client = _new_http_client("https://api.test/v1", timeout_s=1.0)
    client.close()
