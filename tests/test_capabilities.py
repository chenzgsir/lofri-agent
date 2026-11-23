from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from lofri.cli import app
from lofri.config import Settings
from lofri.errors import CapabilityError
from lofri.server.runs import RunManager
from lofri.server.schemas import RunRequest
from lofri.service.capabilities import preflight_task
from lofri.service.project_env import ProjectEnvironment
from lofri.service.provisioning import ProvisionResult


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


def _cli_env(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    monkeypatch.setenv("LOFRI_HOME", str(settings.home))
    monkeypatch.setenv("LOFRI_DB_NAME", settings.db_name)


def _pptx_thread(service, settings: Settings) -> str:  # type: ignore[no-untyped-def]
    service.ensure_project("preflight", settings.workspaces_dir / "preflight")
    return service.create_thread(
        project_name="preflight",
        title="ppt",
        goal="Create a 5-slide pptx deck about Lofri.",
    )


def test_cli_run_provisions_before_executor(
    service, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:  # type: ignore[no-untyped-def]
    _cli_env(monkeypatch, settings)
    monkeypatch.setattr("lofri.service.capabilities._probe", lambda _name: False)
    thread_id = _pptx_thread(service, settings)
    env = ProjectEnvironment(
        settings.home / "envs" / "preflight",
        settings.home / "envs" / "preflight" / "python",
    )
    seen: list[str] = []

    def fake_provision(plan, *, environment):  # type: ignore[no-untyped-def]
        row = service.get_thread(thread_id)
        assert row is not None
        # The executor must not have claimed the thread yet.
        assert row["status"] != "RUNNING", "provisioning ran after the executor started"
        assert environment is env
        assert plan["install"][0]["package"] == "python-pptx"
        seen.append("provision")
        return ProvisionResult(True, installed=["python-pptx"])

    monkeypatch.setattr(
        "lofri.service.capabilities.ensure_project_env", lambda *a, **k: env
    )
    monkeypatch.setattr("lofri.service.capabilities.provision", fake_provision)

    result = CliRunner().invoke(app, ["run", thread_id, "--fake", "--steps", "3"])
    assert result.exit_code == 0, result.output
    assert "COMPLETED" in result.output
    assert seen == ["provision"]
    row = service.get_thread(thread_id)
    assert row is not None and str(row["env_dir"]) == str(env.path)
    types = [event.type for event in service.list_events(thread_id)]
    assert "preflight" in types
    assert types.index("preflight") < types.index("provision")


def test_cli_run_blocks_when_auto_provision_disabled(
    service, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:  # type: ignore[no-untyped-def]
    _cli_env(monkeypatch, settings)
    monkeypatch.setenv("LOFRI_AUTO_PROVISION", "false")
    monkeypatch.setattr("lofri.service.capabilities._probe", lambda _name: False)
    thread_id = _pptx_thread(service, settings)

    result = CliRunner().invoke(app, ["run", thread_id, "--fake", "--steps", "3"])
    assert result.exit_code == 2, result.output
    assert "capability preflight blocked" in result.output
    assert "Traceback" not in result.output
    row = service.get_thread(thread_id)
    assert row is not None and row["status"] == "PENDING"


def test_cli_run_blocks_when_project_policy_denies_provisioning(
    service, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:  # type: ignore[no-untyped-def]
    _cli_env(monkeypatch, settings)
    monkeypatch.setattr("lofri.service.capabilities._probe", lambda _name: False)
    thread_id = _pptx_thread(service, settings)
    service.update_project_policy("preflight", {"allowed_provisioning": ["python-docx"]})

    result = CliRunner().invoke(app, ["run", thread_id, "--fake", "--steps", "3"])
    assert result.exit_code == 2, result.output
    assert "provisioning blocked by project policy: python-pptx" in result.output
    row = service.get_thread(thread_id)
    assert row is not None and row["status"] == "PENDING"

