from __future__ import annotations

from pathlib import Path

from lofri.eval import run_golden_suite


def test_golden_suite(tmp_path: Path) -> None:
    results = run_golden_suite(tmp_path)
    assert len(results) == 4
    failed = [item for item in results if not item.ok]
    assert not failed, [(item.name, item.detail) for item in failed]
    assert {item.name for item in results} == {
        "fs_write",
        "approval_resume",
        "review_submit",
        "mcp_tool",
    }
