"""Project-scoped dependency environment backed by the Office capability uv project."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

OFFICE_PROJECT = Path(__file__).resolve().parents[1] / "capabilities" / "office"
OFFICE_LOCK = OFFICE_PROJECT / "uv.lock"
OFFICE_MANIFEST = OFFICE_PROJECT / "pyproject.toml"


def _slug(name: str) -> str:
    safe = "".join(char if char.isalnum() or char in "-_." else "-" for char in name)
    return safe.strip("-")[:80] or "project"


def _python_path(env: Path) -> Path:
    if sys.platform.startswith("win"):
        return env / "Scripts" / "python.exe"
    return env / "bin" / "python"


def lock_digest() -> str:
    digest = hashlib.sha256()
    digest.update(OFFICE_LOCK.read_bytes())
    digest.update(OFFICE_MANIFEST.read_bytes())
    return digest.hexdigest()


@dataclass(frozen=True)
class ProjectEnvironment:
    path: Path
    python: Path

    def as_dict(self) -> dict[str, str]:
        return {"path": str(self.path), "python": str(self.python)}


def ensure(project_name: str, home: Path) -> ProjectEnvironment:
    """Create/reuse a project-scoped venv keyed by the Office uv.lock."""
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


def sync(env: ProjectEnvironment, *, timeout_s: int = 180) -> subprocess.CompletedProcess[str]:
    """Install the frozen Office lock into the project environment."""
    return subprocess.run(
        [
            "uv",
            "sync",
            "--project",
            str(OFFICE_PROJECT),
            "--frozen",
            "--no-dev",
        ],
        capture_output=True,
        text=True,
        timeout=timeout_s,
        check=False,
        env={
            **os.environ,
            "UV_PROJECT_ENVIRONMENT": str(env.path),
        },
    )
