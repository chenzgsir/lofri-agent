"""Fetch GitHub PR refs into a local workspace before a webhook-triggered review."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from lofri.errors import LofriError

_REF_RE = re.compile(r"^[A-Za-z0-9._/-]+$")


class GitSyncError(LofriError):
    pass


def _check_ref(ref: str, label: str) -> str:
    if not ref or ref.startswith("-") or ".." in ref or not _REF_RE.match(ref):
        raise GitSyncError(f"invalid {label} ref: {ref!r}")
    return ref


def fetch_pr_refs(
    workspace: str | Path,
    *,
    base: str,
    head: str,
    pr_number: int,
    remote: str = "origin",
    timeout_s: float = 60.0,
) -> tuple[str, str]:
    """Fetch base + PR head into remote-tracking refs; return review refs."""
    if pr_number <= 0:
        raise GitSyncError("pr_number must be positive")
    workspace = Path(workspace)
    if not (workspace / ".git").exists():
        raise GitSyncError(f"workspace is not a git clone: {workspace}")
    base = _check_ref(base, "base")
    head = _check_ref(head, "head")
    pr_ref = f"refs/remotes/{remote}/pr-{pr_number}"
    attempts = [
        [
            f"+refs/heads/{base}:refs/remotes/{remote}/{base}",
            f"+refs/pull/{pr_number}/head:{pr_ref}",
        ],
        [
            f"+refs/heads/{base}:refs/remotes/{remote}/{base}",
            f"+refs/heads/{head}:refs/remotes/{remote}/{head}",
        ],
    ]
    last_error = ""
    for specs in attempts:
        try:
            completed = subprocess.run(
                ["git", "-C", str(workspace), "fetch", "--no-tags", remote, *specs],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            last_error = str(exc)
            continue
        if completed.returncode == 0:
            if "pull/" in specs[1]:
                return f"{remote}/{base}", f"{remote}/pr-{pr_number}"
            return f"{remote}/{base}", f"{remote}/{head}"
        last_error = (completed.stderr or completed.stdout or "").strip()[-1000:]
    raise GitSyncError(f"git fetch failed: {last_error}")
