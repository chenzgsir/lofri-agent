from __future__ import annotations

import os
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


def _docker_project(service: ThreadService, tmp_path: Path, name: str) -> str:
    service.ensure_project(name, tmp_path / name)
    service.update_project_policy(
        name,
        {"sandbox": "docker", "trust_level": "untrusted", "sandbox_image": "busybox:latest"},
    )
    return service.create_thread(project_name=name, title="x", goal="x")


@pytest.mark.skipif(not _docker_busybox_ready(), reason="docker + busybox image required")
def test_docker_boundary_denies_host_writes_and_network(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    thread_id = _docker_project(service, tmp_path, "boundary")
    workspace = tmp_path / "boundary"
    denied = execute_tool(
        service,
        thread_id,
        None,
        "shell_exec",
        {"command": "echo pwned >> /etc/passwd"},
    )
    assert denied["ok"] is False
    assert "Permission denied" in denied["stderr"]

    offline = execute_tool(
        service,
        thread_id,
        None,
        "shell_exec",
        {"command": "ip route"},
    )
    assert offline["ok"] is True
    assert offline["stdout"].strip() == "", "network namespace must be empty"

    allowed = execute_tool(
        service,
        thread_id,
        None,
        "shell_exec",
        {"command": "echo inside > allowed.txt"},
    )
    assert allowed["ok"] is True, allowed
    assert (workspace / "allowed.txt").read_text(encoding="utf-8").strip() == "inside"


@pytest.mark.skipif(not _docker_busybox_ready(), reason="docker + busybox image required")
def test_docker_does_not_inject_the_host_project_env(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    """A host venv cannot cross into a Linux container; leaking its PATH broke sh."""
    thread_id = _docker_project(service, tmp_path, "envleak")
    env_dir = tmp_path / "env"
    (env_dir / ("Scripts" if os.name == "nt" else "bin")).mkdir(parents=True)
    service.set_thread_env(thread_id, str(env_dir))

    result = execute_tool(
        service,
        thread_id,
        None,
        "shell_exec",
        {"command": "/bin/busybox env"},
    )
    assert result["ok"] is True, result
    assert result["stdout"].strip(), "the container must still have a usable environment"
    assert "VIRTUAL_ENV" not in result["stdout"]
    assert str(env_dir) not in result["stdout"]
    assert "Scripts" not in result["stdout"]
    assert "docker sandbox" in result["env_warning"]


def test_local_keeps_the_project_env(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    service.ensure_project("localenv", tmp_path / "localenv")
    service.update_project_policy("localenv", {"sandbox": "local", "trust_level": "dev"})
    thread_id = service.create_thread(project_name="localenv", title="x", goal="x")
    env_dir = tmp_path / "env"
    (env_dir / ("Scripts" if os.name == "nt" else "bin")).mkdir(parents=True)
    service.set_thread_env(thread_id, str(env_dir))

    result = execute_tool(
        service,
        thread_id,
        None,
        "shell_exec",
        {"command": 'python -c "import os;print(os.environ.get(\'VIRTUAL_ENV\',\'\'))"'},
    )
    assert result["ok"] is True, result
    assert str(env_dir) in result["stdout"]
    assert "env_warning" not in result


def test_os_on_windows_names_a_usable_alternative(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("lofri.sandbox.backends.sys.platform", "win32")
    monkeypatch.setattr(
        "lofri.sandbox.backends.shutil.which",
        lambda name: "/usr/bin/docker" if name == "docker" else None,
    )
    with pytest.raises(SandboxUnavailable) as excinfo:
        resolve_sandbox({"sandbox": "os", "trust_level": "trusted"})
    message = str(excinfo.value)
    assert "do not exist on Windows" in message
    assert "--sandbox docker" in message


def test_os_on_windows_without_docker_says_install_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("lofri.sandbox.backends.sys.platform", "win32")
    monkeypatch.setattr("lofri.sandbox.backends.shutil.which", lambda _name: None)
    with pytest.raises(SandboxUnavailable) as excinfo:
        resolve_sandbox({"sandbox": "os", "trust_level": "trusted"})
    message = str(excinfo.value)
    assert "do not exist on Windows" in message
    assert "install Docker Desktop" in message
    assert "--sandbox docker" not in message
