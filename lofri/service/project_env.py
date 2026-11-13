"""Project-scoped dependency environments (not per-thread)."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from lofri.service.provisioning import load_lock

_LOCK_PATH = Path(__file__).resolve().parents[1] / "provisioning.lock.json"


def _slug(name: str) -> str:
    safe = "".join(char if char.isalnum() or char in "-_." else "-" for char in name)
    return safe.strip("-")[:80] or "project"


def _python_path(env: Path) -> Path:
    if sys.platform.startswith("win"):
        return env / "Scripts" / "python.exe"
    return env / "bin" / "python"


def lock_digest() -> str:
    return hashlib.sha256(_LOCK_PATH.read_bytes()).hexdigest()


@dataclass(frozen=True)
class ProjectEnvironment:
    path: Path
    python: Path

    def as_dict(self) -> dict[str, str]:
        return {"path": str(self.path), "python": str(self.python)}


def ensure(project_name: str, home: Path) -> ProjectEnvironment:
    """Create/reuse a project-scoped venv keyed by the provisioning lock."""
    env = (home / "envs" / _slug(project_name)).resolve()
    python = _python_path(env)
    marker = env / "lofri-env.json"
    digest = lock_digest()
    if python.exists() and marker.exists():
        try:
            if json.loads(marker.read_text(encoding="utf-8")).get("lock") == digest:
                return ProjectEnvironment(env, python)
        except (ValueError, OSError):
            pass
    env.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        ["uv", "venv", str(env)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if result.returncode != 0 or not python.exists():
        raise RuntimeError(
            f"failed to create project env {env}: {result.stderr[-500:]}"
        )
    marker.write_text(
        json.dumps({"project": project_name, "lock": digest}), encoding="utf-8"
    )
    return ProjectEnvironment(env, python)


def package_versions() -> dict[str, str]:
    return {
        name: str(value.get("version"))
        for name, value in load_lock().items()
    }
