"""Controlled capability provisioning through the frozen Office uv project."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from typing import Any

from lofri.service.project_env import ProjectEnvironment, sync


@dataclass
class ProvisionResult:
    ok: bool
    installed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    error: str = ""
    log: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "installed": self.installed,
            "skipped": self.skipped,
            "error": self.error,
            "log": self.log[-3000:],
        }


def module_available_in(python: str, module: str) -> bool:
    try:
        result = subprocess.run(
            [
                python,
                "-c",
                "import importlib.util,sys;"
                f"sys.exit(0 if importlib.util.find_spec({module!r}) else 1)",
            ],
            capture_output=True,
            timeout=20,
            check=False,
        )
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def provision(
    plan: dict[str, Any], *, environment: ProjectEnvironment
) -> ProvisionResult:
    """Install/verify the frozen Office capability lock in a project env."""
    install = list(plan.get("install") or [])
    if not install:
        return ProvisionResult(True)
    result = sync(environment)
    log = (result.stdout or "") + (result.stderr or "")
    if result.returncode != 0:
        return ProvisionResult(
            False,
            error=f"uv sync failed: {(result.stderr or result.stdout)[-500:]}",
            log=log,
        )
    modules = [
        str(item.get("module"))
        for item in install
        if str(item.get("module") or "")
    ]
    missing = [
        module
        for module in modules
        if not module_available_in(str(environment.python), module)
    ]
    if missing:
        return ProvisionResult(
            False,
            error="frozen lock installed but modules missing: " + ", ".join(missing),
            log=log,
        )
    return ProvisionResult(
        True,
        installed=[str(item.get("package")) for item in install],
        log=log,
    )
