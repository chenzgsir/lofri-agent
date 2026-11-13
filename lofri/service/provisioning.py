"""Controlled capability provisioning.

Only pinned, hash-verified recipes are installed; the Executor never runs pip.
Target is the current Lofri runtime environment.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_LOCK_PATH = Path(__file__).resolve().parents[1] / "provisioning.lock.json"


def module_available(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


def module_available_in(python: str, module: str) -> bool:
    try:
        result = subprocess.run(
            [
                python,
                "-c",
                "import importlib.util,sys;"
                "sys.exit(0 if importlib.util.find_spec('" + module + "') else 1)",
            ],
            capture_output=True,
            timeout=20,
            check=False,
        )
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _available(python: str | None, module: str) -> bool:
    return module_available(module) if not python else module_available_in(python, module)


def load_lock() -> dict[str, dict[str, str]]:
    value = json.loads(_LOCK_PATH.read_text(encoding="utf-8"))
    packages = value.get("packages")
    return packages if isinstance(packages, dict) else {}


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


def provision(
    plan: dict[str, Any], *, timeout_s: int = 120, python: str | None = None
) -> ProvisionResult:
    """Install only pinned, hash-verified recipes from the local lock file."""
    executable = python or sys.executable
    installed: list[str] = []
    skipped: list[str] = []
    logs: list[str] = []
    lock = load_lock()
    for recipe in plan.get("install") or []:
        package = str(recipe.get("package") or "")
        version = str(recipe.get("version") or "")
        module = str(recipe.get("module") or "")
        if not package or not version or not module:
            return ProvisionResult(False, installed, skipped, "invalid recipe")
        locked = lock.get(package)
        if not isinstance(locked, dict):
            return ProvisionResult(False, installed, skipped, f"not in lock: {package}")
        if (
            str(locked.get("version")) != version
            or str(locked.get("module")) != module
            or not str(locked.get("sha256") or "")
        ):
            return ProvisionResult(False, installed, skipped, f"lock mismatch: {package}")
        if _available(python, module):
            skipped.append(package)
            continue
        requirements_path = ""
        with tempfile.NamedTemporaryFile(
            "w", suffix=".txt", delete=False, encoding="utf-8"
        ) as requirements:
            requirements.write(
                f"{package}=={version} --hash=sha256:{locked['sha256']}\n"
            )
            requirements_path = requirements.name
        try:
            command = [
                "uv",
                "pip",
                "install",
                "--python",
                executable,
                "--no-deps",
                "--require-hashes",
                "-r",
                requirements_path,
            ]
            try:
                result = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                return ProvisionResult(
                    False,
                    installed,
                    skipped,
                    f"provision command failed: {type(exc).__name__}: {exc}",
                    "\n".join(logs),
                )
            logs.extend([result.stdout, result.stderr])
            if result.returncode != 0:
                return ProvisionResult(
                    False,
                    installed,
                    skipped,
                    f"hash-verified install failed for {package}: "
                    f"{result.stderr[-500:]}",
                    "\n".join(logs),
                )
        finally:
            if requirements_path:
                Path(requirements_path).unlink(missing_ok=True)
        if not _available(python, module):
            return ProvisionResult(
                False,
                installed,
                skipped,
                f"installed {package} but module {module} is not importable",
                "\n".join(logs),
            )
        installed.append(package)
    return ProvisionResult(True, installed, skipped, "", "\n".join(logs))
