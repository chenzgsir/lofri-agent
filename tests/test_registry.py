from __future__ import annotations

from pathlib import Path

import pytest

from lofri.config import Settings
from lofri.errors import ConfigError
from lofri.llm.registry import (
    PROVIDERS,
    clear_preference,
    find_model,
    get_provider,
    model_price,
    provider_ids,
    resolve_config,
    save_preference,
)


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    values: dict[str, object] = {"home": tmp_path / "home", "_env_file": None}
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def test_registry_integrity() -> None:
    ids = provider_ids()
    assert len(ids) >= 15
    assert len(ids) == len(set(ids))
    for provider_id in ids:
        spec = PROVIDERS[provider_id]
        assert spec.id == provider_id
        assert spec.label
        assert spec.protocol in {"openai", "anthropic", "azure"}
        if spec.requires_api_key:
            assert spec.api_key_envs, f"{provider_id} needs an api key env"
        model_ids = [model.id for model in spec.models]
        assert len(model_ids) == len(set(model_ids)), f"{provider_id} duplicate models"


def test_provider_aliases() -> None:
    assert get_provider("claude").id == "anthropic"
    assert get_provider("gemini").id == "google"
    assert get_provider("kimi").id == "moonshot"
    assert get_provider("local").id == "ollama"


def test_resolve_provider_defaults(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    resolved = resolve_config(_settings(tmp_path, llm_provider="deepseek"))
    assert resolved.provider == "deepseek"
    assert resolved.model == "deepseek-chat"
    assert resolved.base_url == "https://api.deepseek.com/v1"
    assert resolved.api_key == "sk-test"
    assert resolved.protocol == "openai"


def test_resolve_requires_api_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(ConfigError):
        resolve_config(_settings(tmp_path, llm_provider="openai"))


def test_resolve_custom_provider(tmp_path: Path) -> None:
    resolved = resolve_config(
        _settings(
            tmp_path,
            llm_provider="custom",
            llm_base_url="http://127.0.0.1:9000/v1",
            llm_model="served-model",
        )
    )
    assert resolved.provider == "custom"
    assert resolved.protocol == "openai"
    assert resolved.model == "served-model"


def test_resolve_preference(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    settings = _settings(tmp_path)
    save_preference(settings.home, provider="deepseek", model="deepseek-reasoner")
    resolved = resolve_config(settings)
    assert resolved.provider == "deepseek"
    assert resolved.model == "deepseek-reasoner"
    assert resolved.source == "preference"


def test_resolve_env_beats_preference(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    monkeypatch.setenv("MOONSHOT_API_KEY", "sk-moon")
    settings = _settings(tmp_path, llm_provider="moonshot", llm_model="moonshot-v1-128k")
    save_preference(settings.home, provider="deepseek", model="deepseek-chat")
    resolved = resolve_config(settings)
    assert resolved.provider == "moonshot"
    assert resolved.model == "moonshot-v1-128k"


def test_resolve_unknown_provider(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        resolve_config(_settings(tmp_path, llm_provider="not-a-vendor"))


def test_scripted_resolution(tmp_path: Path) -> None:
    resolved = resolve_config(_settings(tmp_path, llm_provider="scripted"))
    assert resolved.protocol == "scripted"
    assert resolved.model == "scripted-demo"


def test_opencode_go_provider(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "oc-test")
    resolved = resolve_config(_settings(tmp_path, llm_provider="opencode-go"))
    assert resolved.provider == "opencode-go"
    assert resolved.model == "deepseek-v4.1-flash"
    assert resolved.base_url == "https://opencode.ai/inference/go/v1"
    assert resolved.session_header is True
    assert resolved.model_spec is not None
    assert resolved.model_spec.context_window == 1_000_000
    assert get_provider("opencode").id == "opencode-go"
    free_model = find_model("opencode-go", "hungerg-free")
    assert free_model is not None
    assert free_model.free is True
    assert model_price("hungerg-free", tmp_path / "home") == (0.0, 0.0)


def test_opencode_go_uses_dsh_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dsh = tmp_path / "dsh"
    dsh.mkdir()
    (dsh / ".credentials.yaml").write_text(
        "version: 1\nrefs:\n  OPENCODE_GO_API_KEY: oc-test\n", encoding="utf-8"
    )
    monkeypatch.setenv("DSH_HOME", str(dsh))
    monkeypatch.delenv("OPENCODE_GO_API_KEY", raising=False)
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    resolved = resolve_config(_settings(tmp_path, llm_provider="opencode-go"))
    assert resolved.api_key == "oc-test"
    assert resolved.key_source == "dsh"

    monkeypatch.setenv("LOFRI_DSH_CREDENTIALS", "0")
    with pytest.raises(ConfigError):
        resolve_config(_settings(tmp_path, llm_provider="opencode-go"))


def test_clear_preference(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    save_preference(settings.home, provider="ollama", model="qwen2.5:14b")
    clear_preference(settings.home)
    with pytest.raises(ConfigError):
        resolve_config(settings)
