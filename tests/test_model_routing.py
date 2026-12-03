from __future__ import annotations

from pathlib import Path

import pytest

from lofri.config import Settings
from lofri.llm.client import ScriptedLLM, default_demo_script
from lofri.llm.discovery import ModelCatalog
from lofri.llm.registry import resolve_config
from lofri.llm.routing import route_continuous_settings
from lofri.server.runs import RunManager
from lofri.server.schemas import RunRequest
from lofri.service.iteration import IterationService
from lofri.service.thread_service import ThreadService


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "home": tmp_path / "home",
        "db_name": "routing.db",
        "llm_provider": "opencode-go",
        "llm_api_key": "oc-test",
        "_env_file": None,
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def test_continuous_routing_prefers_free_model_and_respects_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "lofri.llm.routing.discover_catalog",
        lambda _resolved, _home: (
            ModelCatalog(
                models=("deepseek-v4.1-flash", "beam-free", "hungerg-free"),
                free_models=("beam-free", "hungerg-free"),
            ),
            "live",
        ),
    )
    settings = _settings(tmp_path)
    assert route_continuous_settings(settings, continuous=True).llm_model == "hungerg-free"
    assert route_continuous_settings(settings, continuous=False).llm_model is None
    assert (
        route_continuous_settings(settings, continuous=True, explicit_model=True).llm_model
        is None
    )
    configured = settings.model_copy(update={"llm_model": "deepseek-v4.1-flash"})
    assert route_continuous_settings(configured, continuous=True).llm_model == "hungerg-free"
    assert (
        route_continuous_settings(
            configured, continuous=True, explicit_model=True
        ).llm_model
        == "deepseek-v4.1-flash"
    )
    disabled = settings.model_copy(update={"llm_prefer_free_for_iteration": False})
    assert route_continuous_settings(disabled, continuous=True).llm_model is None


def test_continuous_routing_skips_free_models_without_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "lofri.llm.routing.discover_catalog",
        lambda _resolved, _home: (
            ModelCatalog(
                models=("beam-free", "hungerg-free"),
                free_models=("beam-free", "hungerg-free"),
                non_tool_models=("hungerg-free",),
            ),
            "live",
        ),
    )
    routed = route_continuous_settings(_settings(tmp_path), continuous=True)
    assert routed.llm_model == "beam-free"


def test_run_manager_routes_only_continuous_threads_to_free_model(
    service: ThreadService,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(tmp_path)
    monkeypatch.setattr(
        "lofri.llm.routing.discover_catalog",
        lambda _resolved, _home: (
            ModelCatalog(
                models=("deepseek-v4.1-flash", "hungerg-free"),
                free_models=("hungerg-free",),
            ),
            "live",
        ),
    )
    service.ensure_project("routing", settings.workspaces_dir / "routing")
    continuous_id = service.create_thread(
        project_name="routing", title="continuous", goal="write hello.txt then finish"
    )
    ordinary_id = service.create_thread(
        project_name="routing", title="ordinary", goal="write hello.txt then finish"
    )
    explicit_id = service.create_thread(
        project_name="routing", title="explicit", goal="write hello.txt then finish"
    )
    IterationService(service.db, service).enable(continuous_id)
    seen: list[str | None] = []

    def factory(candidate: Settings) -> ScriptedLLM:
        selected = resolve_config(candidate, require_key=False).model
        seen.append(selected)
        return ScriptedLLM(default_demo_script(), model=selected)

    manager = RunManager(service, settings, llm_factory=factory)
    continuous = manager.start(continuous_id, RunRequest())
    assert continuous.model == "hungerg-free"
    manager.wait(continuous_id, timeout_s=20)

    ordinary = manager.start(ordinary_id, RunRequest())
    assert ordinary.model == "deepseek-v4.1-flash"
    manager.wait(ordinary_id, timeout_s=20)

    explicit = manager.start(explicit_id, RunRequest(model="deepseek-v4-pro"))
    assert explicit.model == "deepseek-v4-pro"
    manager.wait(explicit_id, timeout_s=20)
    assert seen == ["hungerg-free", "deepseek-v4.1-flash", "deepseek-v4-pro"]
