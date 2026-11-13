"""Controlled capability provisioning.

Only known, pinned recipes are installed; the Executor never runs pip itself.
Target is the Lofri runtime environment (the process that executes tools).
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Any


def module_available(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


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


def provision(plan: dict[str, Any], *, timeout_s: int = 120) -> ProvisionResult:
    """Install pinned recipes into the current Lofri environment.

    The caller must snapshot/approve policy; this function only executes the
    already-approved recipes and verifies imports.
    """
    installed: list[str] = []
    skipped: list[str] = []
    logs: list[str] = []
    for recipe in plan.get("install") or []:
        package = str(recipe.get("package") or "")
        version = str(recipe.get("version") or "")
        module = str(recipe.get("module") or "")
        if not package or not version or not module:
            return ProvisionResult(False, installed, skipped, "invalid recipe")
        if module_available(module):
            skipped.append(package)
            continue
        spec = f"{package}=={version}"
        commands = [
            ["uv", "pip", "install", "--python", sys.executable, spec],
            [sys.executable, "-m", "pip", "install", spec],
        ]
        last_error = ""
        for command in commands:
            try:
                result = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                continue
            logs.append(result.stdout)
            logs.append(result.stderr)
            if result.returncode == 0:
                break
            last_error = f"exit {result.returncode}: {result.stderr[-500:]}"
        else:
            return ProvisionResult(
                False,
                installed,
                skipped,
                f"failed to install {spec}: {last_error}",
                "\n".join(logs),
            )
        if not module_available(module):
            return ProvisionResult(
                False,
                installed,
                skipped,
                f"installed {spec} but module {module} is not importable",
                "\n".join(logs),
            )
        installed.append(package)
    return ProvisionResult(True, installed, skipped, "", "\n".join(logs))
