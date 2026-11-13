from __future__ import annotations

from pathlib import Path

from lofri.service.workspace_audit import audit_workspace


def test_artifact_paths_are_audited_without_git(tmp_path: Path) -> None:
    goal = "Create docs/expected.md and only that file."
    audit = audit_workspace(
        goal,
        tmp_path,
        artifacts=["docs/expected.md", "root-copy.md"],
    )
    assert audit["available"] is True
    assert audit["expected"] == ["docs/expected.md"]
    assert audit["unexpected"] == ["root-copy.md"]


def test_generated_paths_are_ignored(tmp_path: Path) -> None:
    audit = audit_workspace(
        "Create docs/expected.md",
        tmp_path,
        artifacts=[
            "docs/expected.md",
            "__pycache__/x.pyc",
            ".pytest_cache/v/cache",
        ],
    )
    assert audit["unexpected"] == []
