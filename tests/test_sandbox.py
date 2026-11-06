from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from lofri.config import Settings
from lofri.sandbox import (
    DockerSandbox,
    LocalSandbox,
    SandboxUnavailable,
    resolve_sandbox,
    sandbox_status,
)
from lofri.service.thread_service import ThreadService
from lofri.tools.runtime import ToolError, execute_tool


def test_auto_dev_defaults_to_local() -> None:
    sandbox = resolve_sandbox({})
    assert sandbox.name == "local"
    assert sandbox.warning


def test_local_sandbox_runs_command(tmp_path: Path) -> None:
    result = LocalSandbox().run("echo sandbox-local", cwd=tmp_path, timeout_s=10)
    assert result["ok"] is True
    assert result["sandbox"] == "local"
    assert "sandbox-local" in result["stdout"]


def test_local_rejected_for_trusted() -> None:
    with pytest.raises(SandboxUnavailable):
        resolve_sandbox({"trust_level": "trusted", "sandbox": "local"})


def test_untrusted_requires_docker() -> None:
    try:
        sandbox = resolve_sandbox({"trust_level": "untrusted"})
    except SandboxUnavailable:
        return
    assert sandbox.name == "docker"


@pytest.mark.skipif(not sys.platform.startswith("win32"), reason="Windows-specific")
def test_os_sandbox_unavailable_on_windows() -> None:
    with pytest.raises(SandboxUnavailable):
        resolve_sandbox({"sandbox": "os"})


def test_sandbox_status_has_backends() -> None:
    status = sandbox_status()
    assert status["local"] is True
    assert isinstance(status["os"], bool)
    assert isinstance(status["docker"], bool)


def test_project_policy_roundtrip(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    service.ensure_project("policy", tmp_path / "policy")
    policy = service.update_project_policy(
        "policy", {"sandbox": "os", "trust_level": "trusted"}
    )
    assert policy["sandbox"] == "os"
    thread_id = service.create_thread(project_name="policy", title="x", goal="x")
    assert service.get_project_policy(thread_id)["trust_level"] == "trusted"


@pytest.mark.skipif(not sys.platform.startswith("win32"), reason="Windows-specific")
def test_configured_unavailable_sandbox_fails_closed(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    service.ensure_project("closed", tmp_path / "closed")
    service.update_project_policy("closed", {"sandbox": "os", "trust_level": "trusted"})
    thread_id = service.create_thread(project_name="closed", title="x", goal="x")
    with pytest.raises(ToolError):
        execute_tool(service, thread_id, None, "shell_exec", {"command": "echo hi"})


def _docker_busybox_ready() -> bool:
    if not DockerSandbox().available:
        return False
    checked = subprocess.run(
        ["docker", "image", "inspect", "busybox:latest"],
        capture_output=True,
        text=True,
        check=False,
    )
    return checked.returncode == 0


@pytest.mark.skipif(not _docker_busybox_ready(), reason="docker + busybox image required")
def test_docker_backend_runs_shell(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    service.ensure_project("docker", tmp_path / "docker")
    service.update_project_policy(
        "docker",
        {
            "sandbox": "docker",
            "trust_level": "untrusted",
            "sandbox_image": "busybox:latest",
        },
    )
    thread_id = service.create_thread(project_name="docker", title="x", goal="x")
    result = execute_tool(
        service, thread_id, None, "shell_exec", {"command": "echo docker-ok"}
    )
    assert result["ok"] is True, result
    assert result["sandbox"] == "docker"
    assert "docker-ok" in result["stdout"]
