"""Post-run workspace audit: compare changed files with paths named in the goal."""

from __future__ import annotations

import subprocess
from pathlib import Path

from lofri.service.goal_scope import goal_paths, is_restricted


def changed_paths(workspace: Path) -> list[str] | None:
    """Return git status paths, or None when the workspace is not a git worktree."""
    try:
        result = subprocess.run(
            ["git", "-C", str(workspace), "status", "--porcelain"],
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
        paths.append(raw.replace("\\", "/").lstrip("./"))
    return sorted(set(paths))


def audit_workspace(goal: str, workspace: Path) -> dict[str, object]:
    changed = changed_paths(workspace)
    expected = goal_paths(goal)
    if changed is None:
        return {
            "available": False,
            "restricted": is_restricted(goal),
            "expected": expected,
            "changed": [],
            "unexpected": [],
        }
    unexpected = [
        path
        for path in changed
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
        "changed": changed,
        "unexpected": unexpected,
    }
