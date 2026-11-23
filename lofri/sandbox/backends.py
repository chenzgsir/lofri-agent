"""Sandbox backends: local / OS-level / Docker.

Security honesty:
* ``local``  = plain subprocess, NOT a security boundary (dev/trusted only).
* ``os``     = Linux bubblewrap (ro-root, workspace rw, net off) / macOS Seatbelt.
* ``docker`` = hardened one-shot container (no network by default).
Resolution is fail-closed: an explicitly configured backend that is unavailable
raises instead of silently falling back.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lofri.errors import LofriError

LOCAL_WARNING = "local sandbox is not a security boundary"
DEFAULT_DOCKER_IMAGE = "python:3.12-slim"


class SandboxUnavailable(LofriError):
    pass


def _base_env(workspace: Path) -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": str(workspace),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TERM": "dumb",
    }


@dataclass
class Sandbox:
    name: str

    @property
    def available(self) -> bool:
        return True

    @property
    def warning(self) -> str | None:
        return None

    def run(
        self,
        command: str | list[str],
        *,
        cwd: Path,
        timeout_s: int,
        allow_network: bool = False,
        env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        raise NotImplementedError


class LocalSandbox(Sandbox):
    def __init__(self) -> None:
        super().__init__(name="local")

    @property
    def warning(self) -> str | None:
        return LOCAL_WARNING

    def run(
        self,
        command: str | list[str],
        *,
        cwd: Path,
        timeout_s: int,
        allow_network: bool = False,
        env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        del allow_network
        process_env = os.environ.copy()
        # Never leak the caller's virtualenv into a project worktree: uv/npm
        # would otherwise resolve against the wrong checkout.
        for key in ("VIRTUAL_ENV", "PYTHONPATH", "PYTHONHOME"):
            process_env.pop(key, None)
        if env:
            process_env.update(env)
        try:
            completed = subprocess.run(
                command,
                shell=isinstance(command, str),
                cwd=str(cwd),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s,
                env=process_env,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "sandbox": self.name, "error": f"timeout after {timeout_s}s"}
        except OSError as exc:
            return {"ok": False, "sandbox": self.name, "error": str(exc)}
        return _result(self.name, completed)


def _result(sandbox: str, completed: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    stdout = completed.stdout or ""
    stderr = completed.stderr or ""
    return {
        "ok": completed.returncode == 0,
        "sandbox": sandbox,
        "returncode": completed.returncode,
        "stdout": _truncate(stdout),
        "stderr": _truncate(stderr),
        "truncated": len(stdout) > 8192 or len(stderr) > 8192,
    }


def _truncate(text: str, limit: int = 8192) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n…[truncated {len(text) - limit} chars]"


def _as_shell_command(command: str | list[str]) -> str:
    return command if isinstance(command, str) else shlex.join(command)


class OsSandbox(Sandbox):
    """Linux bubblewrap / macOS Seatbelt. Best-effort OS boundary, not a VM."""

    def __init__(self) -> None:
        super().__init__(name="os")

    @property
    def available(self) -> bool:
        if sys.platform.startswith("linux"):
            return shutil.which("bwrap") is not None
        if sys.platform == "darwin":
            return shutil.which("sandbox-exec") is not None
        return False

    def run(
        self,
        command: str | list[str],
        *,
        cwd: Path,
        timeout_s: int,
        allow_network: bool = False,
        env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        del env
        if sys.platform.startswith("linux"):
            return self._run_linux(
                command, cwd=cwd, timeout_s=timeout_s, allow_network=allow_network
            )
        if sys.platform == "darwin":
            return self._run_macos(
                command, cwd=cwd, timeout_s=timeout_s, allow_network=allow_network
            )
        raise SandboxUnavailable("OS sandbox is not available on this platform")

    def _run_linux(
        self,
        command: str | list[str],
        *,
        cwd: Path,
        timeout_s: int,
        allow_network: bool,
    ) -> dict[str, Any]:
        bwrap = shutil.which("bwrap")
        if bwrap is None:
            raise SandboxUnavailable("bubblewrap (bwrap) is not installed")
        args: list[str] = [
            bwrap,
            "--die-with-parent",
            "--new-session",
            "--unshare-pid",
            "--unshare-ipc",
            "--unshare-uts",
        ]
        if not allow_network:
            args.append("--unshare-net")
        for system_dir in ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc"):
            if Path(system_dir).exists():
                args.extend(["--ro-bind", system_dir, system_dir])
        args.extend(["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"])
        args.extend(["--bind", str(cwd), str(cwd), "--chdir", str(cwd)])
        env = _base_env(cwd)
        args.append("--clearenv")
        for key, value in env.items():
            args.extend(["--setenv", key, value])
        args.extend(["--", *_command_argv(command)])
        return self._spawn(args, timeout_s)

    def _run_macos(
        self,
        command: str | list[str],
        *,
        cwd: Path,
        timeout_s: int,
        allow_network: bool,
    ) -> dict[str, Any]:
        sandbox_exec = shutil.which("sandbox-exec")
        if sandbox_exec is None:
            raise SandboxUnavailable("sandbox-exec is not available")
        workspace = str(cwd)
        profile = (
            "(version 1)\n"
            "(deny default)\n"
            "(allow process*)\n"
            "(allow sysctl-read)\n"
            "(allow mach-lookup)\n"
            "(allow file-read* (subpath \"/usr\") (subpath \"/bin\") (subpath \"/sbin\")"
            " (subpath \"/System\") (subpath \"/Library\") (subpath \"/private/tmp\"))\n"
            f"(allow file-read* (subpath \"{workspace}\"))\n"
            f"(allow file-write* (subpath \"{workspace}\") (subpath \"/private/tmp\"))\n"
        )
        if allow_network:
            profile += "(allow network*)\n"
        args = [sandbox_exec, "-p", profile, *_command_argv(command)]
        return self._spawn(args, timeout_s)

    def _spawn(self, args: list[str], timeout_s: int) -> dict[str, Any]:
        try:
            completed = subprocess.run(
                args,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "sandbox": self.name, "error": f"timeout after {timeout_s}s"}
        except OSError as exc:
            return {"ok": False, "sandbox": self.name, "error": str(exc)}
        return _result(self.name, completed)


def _command_argv(command: str | list[str]) -> list[str]:
    if isinstance(command, str):
        return ["/bin/sh", "-c", command]
    return list(command)


class DockerSandbox(Sandbox):
    def __init__(self, image: str | None = None) -> None:
        super().__init__(name="docker")
        self.image = image or os.environ.get("LOFRI_SANDBOX_IMAGE", DEFAULT_DOCKER_IMAGE)

    @property
    def available(self) -> bool:
        return shutil.which("docker") is not None

    def run(
        self,
        command: str | list[str],
        *,
        cwd: Path,
        timeout_s: int,
        allow_network: bool = False,
        env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        docker = shutil.which("docker")
        if docker is None:
            raise SandboxUnavailable("docker CLI is not installed")
        workspace = str(cwd)
        args: list[str] = [
            docker,
            "run",
            "--rm",
            "--init",
            "--pids-limit",
            "256",
            "--memory",
            "1g",
            "--cpus",
            "1",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,size=64m",
            "--user",
            "65534:65534",
            "-e",
            "HOME=/tmp",
            "-e",
            "LANG=C.UTF-8",
            "-v",
            f"{workspace}:/workspace:rw",
            "-w",
            "/workspace",
        ]
        if not allow_network:
            args.extend(["--network", "none"])
        for key, value in (env or {}).items():
            args.extend(["-e", f"{key}={value}"])
        args.extend(["--entrypoint", "/bin/sh", self.image, "-c", _as_shell_command(command)])
        return _spawn_docker(args, timeout_s)


def _spawn_docker(args: list[str], timeout_s: int) -> dict[str, Any]:
    try:
        completed = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s + 30,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "sandbox": "docker", "error": f"timeout after {timeout_s}s"}
    except OSError as exc:
        return {"ok": False, "sandbox": "docker", "error": str(exc)}
    result = _result("docker", completed)
    stderr = completed.stderr or ""
    if completed.returncode != 0 and "Cannot connect to the Docker daemon" in stderr:
        result["error"] = "Docker daemon is not running"
    return result


def _backend(name: str, image: str | None = None) -> Sandbox:
    if name == "local":
        return LocalSandbox()
    if name == "os":
        return OsSandbox()
    if name == "docker":
        return DockerSandbox(image)
    raise SandboxUnavailable(f"unknown sandbox backend: {name}")


def sandbox_status() -> dict[str, Any]:
    return {
        "local": True,
        "os": OsSandbox().available,
        "docker": DockerSandbox().available,
        "platform": sys.platform,
        "docker_image": os.environ.get("LOFRI_SANDBOX_IMAGE", DEFAULT_DOCKER_IMAGE),
    }


def _unavailable_hint(configured: str) -> str:
    if configured == "os" and sys.platform == "win32":
        remedy = (
            "docker is available here, so use `lofri project set <name> --sandbox docker`"
            if DockerSandbox().available
            else "install Docker Desktop for a real boundary"
        )
        return (
            "the OS sandbox needs Linux bubblewrap or macOS Seatbelt, which do not "
            f"exist on Windows; {remedy}"
        )
    return "install it or switch project policy"


def resolve_sandbox(policy: dict[str, Any] | None = None) -> Sandbox:
    """Resolve backend from project policy/env with trust-level enforcement."""
    policy = policy or {}
    trust = str(policy.get("trust_level", "dev"))
    configured = str(policy.get("sandbox") or os.environ.get("LOFRI_SANDBOX_BACKEND", "auto"))
    image = str(policy.get("sandbox_image") or os.environ.get("LOFRI_SANDBOX_IMAGE", "")) or None

    if configured == "auto":
        if trust == "untrusted":
            configured = "docker"
        elif trust == "trusted":
            configured = "os" if OsSandbox().available else "docker"
        else:
            configured = "local"

    if configured == "local" and trust in {"trusted", "untrusted"}:
        raise SandboxUnavailable(
            f"trust_level={trust} requires a real sandbox; local is dev-only"
        )
    if configured == "os" and trust == "untrusted":
        raise SandboxUnavailable("trust_level=untrusted requires docker (or stronger)")
    sandbox = _backend(configured, image)
    if not sandbox.available:
        raise SandboxUnavailable(
            f"sandbox backend '{configured}' is unavailable on {sys.platform}; "
            + _unavailable_hint(configured)
        )
    return sandbox
