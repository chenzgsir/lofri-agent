from __future__ import annotations

from pathlib import Path

import pytest

from lofri.config import Settings
from lofri.errors import CapabilityError
from lofri.server.runs import RunManager
from lofri.server.schemas import RunRequest
from lofri.service.capabilities import preflight_task


def test_fast_path_for_known_simple_task() -> None:
    plan = preflight_task("Create docs/simple.md with one line.")
    assert plan.level == "fast"
    assert plan.action == "run"
    assert plan.recommended_max_steps == 12


def test_deep_path_for_complex_task() -> None:
    plan = preflight_task(
        "Implement a multi-file Python package with a test suite, "
        "run tests, refactor the architecture and verify end-to-end."
    )
    assert plan.level == "deep"
    assert plan.recommended_max_steps == 40


def test_pptx_without_tool_is_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("lofri.service.capabilities._probe", lambda _name: False)
    plan = preflight_task("Create a 5-slide pptx deck about Lofri.")
    assert plan.artifact == "pptx"
    assert plan.action == "provision"
    assert plan.missing == ["python-pptx"]
    assert plan.install and plan.install[0]["package"] == "python-pptx"
    assert plan.fallback


def test_run_manager_blocks_when_auto_provision_disabled(
    service, settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("lofri.service.capabilities._probe", lambda _name: False)
    service.ensure_project("preflight", settings.workspaces_dir / "preflight")
    thread_id = service.create_thread(
        project_name="preflight",
        title="ppt",
        goal="Create a 5-slide pptx deck about Lofri.",
    )
    disabled = settings.model_copy(update={"auto_provision": False})
    manager = RunManager(service, disabled)
    with pytest.raises(CapabilityError):
        manager.start(thread_id, RunRequest(mode="agent", max_steps=8))


def test_project_policy_can_deny_provisioning(
    service, settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("lofri.service.capabilities._probe", lambda _name: False)
    service.ensure_project("preflight", settings.workspaces_dir / "preflight")
    service.update_project_policy(
        "preflight", {"allowed_provisioning": ["python-docx"]}
    )
    thread_id = service.create_thread(
        project_name="preflight",
        title="ppt",
        goal="Create a 5-slide pptx deck about Lofri.",
    )
    manager = RunManager(service, settings)
    with pytest.raises(CapabilityError, match="project policy"):
        manager.start(thread_id, RunRequest(mode="agent", max_steps=8))

