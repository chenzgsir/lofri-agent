from __future__ import annotations

import subprocess
from pathlib import Path

from lofri.git_sync import fetch_pr_refs


def _git(cwd: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return completed.stdout.strip()


def _prepare_repo(tmp_path: Path) -> tuple[Path, Path, str]:
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    seed = tmp_path / "seed"
    subprocess.run(["git", "init", "-q", "-b", "main", str(seed)], check=True)
    _git(seed, "config", "user.email", "test@example.com")
    _git(seed, "config", "user.name", "Test")
    (seed / "app.py").write_text("value = 1\n", encoding="utf-8")
    _git(seed, "add", "-A")
    _git(seed, "commit", "-qm", "base")
    _git(seed, "remote", "add", "origin", str(remote))
    _git(seed, "push", "-q", "origin", "main")

    _git(seed, "checkout", "-qb", "feature")
    (seed / "app.py").write_text("value = 2\nnew_line = True\n", encoding="utf-8")
    _git(seed, "commit", "-qam", "feature")
    _git(seed, "push", "-q", "origin", "feature")
    feature_sha = _git(seed, "rev-parse", "feature")

    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(remote), str(work)], check=True)
    _git(work, "config", "user.email", "test@example.com")
    _git(work, "config", "user.name", "Test")
    return work, remote, feature_sha


def test_fetch_pr_refs_uses_pull_ref(tmp_path: Path) -> None:
    work, remote, feature_sha = _prepare_repo(tmp_path)
    _git(remote, "update-ref", "refs/pull/7/head", feature_sha)
    base, head = fetch_pr_refs(work, base="main", head="feature", pr_number=7)
    assert base == "origin/main"
    assert head == "origin/pr-7"
    assert _git(work, "rev-parse", "origin/pr-7") == feature_sha
    diff = _git(work, "diff", "origin/main...origin/pr-7")
    assert "new_line" in diff


def test_fetch_pr_refs_falls_back_to_branch(tmp_path: Path) -> None:
    work, _remote, _sha = _prepare_repo(tmp_path)
    base, head = fetch_pr_refs(work, base="main", head="feature", pr_number=99)
    assert base == "origin/main"
    assert head == "origin/feature"
    assert "new_line" in _git(work, "diff", "origin/main...origin/feature")
