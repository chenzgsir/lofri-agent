from __future__ import annotations

import subprocess
from pathlib import Path

from lofri.config import Settings
from lofri.issue import build_issue_goal, create_issue_thread
from lofri.service.thread_service import ThreadService
from lofri.worktree import create_worktree


def test_issue_goal_template() -> None:
    goal = build_issue_goal("Fix average([])", note="only calc.py")
    assert "Fix average([])" in goal
    assert "PR_DESCRIPTION.md" in goal
    assert "only calc.py" in goal
    assert "不 commit" in goal


def test_create_issue_thread(service: ThreadService, settings: Settings, tmp_path: Path) -> None:
    service.ensure_project("issue", tmp_path / "issue")
    thread_id = create_issue_thread(
        service, project="issue", issue="Add a test for divide by zero"
    )
    thread = service.get_thread(thread_id)
    assert thread is not None
    assert thread["title"].startswith("Issue:")


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def test_create_worktree(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "app.py").write_text("value = 1\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")

    target = tmp_path / "wt"
    worktree = create_worktree(repo, branch="self/upgrade", target=target)
    assert worktree == target.resolve()
    assert (worktree / "app.py").read_text(encoding="utf-8") == "value = 1\n"
    assert _git(worktree, "rev-parse", "--abbrev-ref", "HEAD") == "self/upgrade"
