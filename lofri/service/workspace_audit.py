"""Post-run workspace audit: compare changed files with paths named in the goal."""

from __future__ import annotations

import subprocess
from pathlib import Path

from lofri.service.goal_scope import goal_paths, is_restricted

_IGNORED_PARTS = {
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    ".venv",
    "node_modules",
    "dist",
    "build",
}


def _normalize(path: str) -> str:
    normalized = path.replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized


def _is_generated(path: str) -> bool:
    parts = path.split("/")
    return (
        any(part in _IGNORED_PARTS for part in parts)
        or path.endswith(".pyc")
        or path.endswith(".pyo")
    )


def changed_paths(workspace: Path) -> list[str] | None:
    """Return git status paths, or None when the workspace is not a git worktree."""
    resolved = workspace.resolve()
    try:
        top = subprocess.run(
            ["git", "-C", str(resolved), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if top.returncode != 0 or Path(top.stdout.strip()).resolve() != resolved:
            return None
        result = subprocess.run(
            ["git", "-C", str(resolved), "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    paths: list[str] = []
    for line in result.stdout.splitlines():
        if len(line) < 4:
            continue
        raw = line[3:].strip()
        if " -> " in raw:
            raw = raw.split(" -> ", 1)[1]
        normalized = _normalize(raw)
        if not _is_generated(normalized):
            paths.append(normalized)
    return sorted(set(paths))


def audit_workspace(
    goal: str, workspace: Path, artifacts: list[str] | None = None
) -> dict[str, object]:
    changed = changed_paths(workspace)
    artifact_paths = [
        _normalize(path)
        for path in (artifacts or [])
        if path and not _is_generated(_normalize(path))
    ]
    observed = sorted(set((changed or []) + artifact_paths))
    expected = goal_paths(goal)
    if changed is None and not artifact_paths:
        return {
            "available": False,
            "restricted": is_restricted(goal),
            "expected": expected,
            "changed": [],
            "unexpected": [],
        }
    unexpected = [
        path
        for path in observed
        if expected
        and not any(
            path == item or path.startswith(item.rstrip("/") + "/")
            for item in expected
        )
    ]
    return {
        "available": True,
        "restricted": is_restricted(goal),
        "expected": expected,
        "changed": observed,
        "unexpected": unexpected,
    }
