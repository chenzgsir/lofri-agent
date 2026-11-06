"""Git worktree helper for isolated self-modification / issue work."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from lofri.errors import LofriError

_BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]+$")


class WorktreeError(LofriError):
    pass


def create_worktree(
    workspace: str | Path,
    *,
    branch: str,
    target: str | Path,
    create_branch: bool = True,
) -> Path:
    workspace = Path(workspace).resolve()
    target = Path(target).resolve()
    if not branch or branch.startswith("-") or ".." in branch or not _BRANCH_RE.match(branch):
        raise WorktreeError(f"invalid branch name: {branch!r}")
    if not (workspace / ".git").exists():
        raise WorktreeError(f"not a git repository: {workspace}")
    if target.exists():
        raise WorktreeError(f"worktree target already exists: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    command = ["git", "-C", str(workspace), "worktree", "add"]
    if create_branch:
        command += ["-b", branch]
    command += [str(target)]
    if not create_branch:
        command += [branch]
    completed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    if completed.returncode != 0:
        raise WorktreeError(
            (completed.stderr or completed.stdout or "git worktree add failed").strip()[-1000:]
        )
    return target
