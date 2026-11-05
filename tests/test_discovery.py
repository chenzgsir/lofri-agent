from __future__ import annotations

from pathlib import Path

import httpx

from lofri.llm.discovery import fetch_models, load_cached, save_cache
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
    save_cache(tmp_path, "deepseek", ["m1", "m2"])
    assert load_cached(tmp_path, "deepseek") == ["m1", "m2"]
    assert load_cached(tmp_path, "missing") is None
