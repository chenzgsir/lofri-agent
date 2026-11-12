from __future__ import annotations

from pathlib import Path

import pytest

from lofri.config import Settings
from lofri.service.policy import evaluate
from lofri.service.thread_service import ThreadService
from lofri.tools.runtime import ToolError, execute_tool


def _thread(service: ThreadService, settings: Settings, tmp_path: Path) -> tuple[str, Path]:
    workspace = tmp_path / "tools-workspace"
    service.ensure_project("tools2", workspace)
    thread_id = service.create_thread(project_name="tools2", title="tools", goal="edit")
    return thread_id, workspace


def test_fs_read_line_range(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    thread_id, workspace = _thread(service, settings, tmp_path)
    (workspace / "lines.txt").write_text(
        "\n".join(f"line-{i}" for i in range(1, 21)), encoding="utf-8"
    )
    result = execute_tool(
        service, thread_id, None, "fs_read", {"path": "lines.txt", "offset": 5, "limit": 3}
    )
    assert result["ok"] is True
    assert result["start_line"] == 5
    assert result["end_line"] == 7
    assert "line-5" in result["content"]
    assert "line-8" not in result["content"]


def test_fs_search_and_edit(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    thread_id, workspace = _thread(service, settings, tmp_path)
    target = workspace / "app.py"
    target.write_text("def main():\n    return 1\n", encoding="utf-8")
    assert evaluate("fs_search", {}).kind == "allow"
    assert evaluate("fs_edit", {}).kind == "allow"

    found = execute_tool(service, thread_id, None, "fs_search", {"pattern": r"def main"})
    assert found["ok"] is True
    assert found["matches"][0]["file"] == "app.py"
    assert found["matches"][0]["line"] == 1

    edited = execute_tool(
        service,
        thread_id,
        None,
        "fs_edit",
        {"path": "app.py", "old_string": "return 1", "new_string": "return 2"},
    )
    assert edited["ok"] is True
    assert "return 2" in target.read_text(encoding="utf-8")
    missing = execute_tool(
        service,
        thread_id,
        None,
        "fs_edit",
        {"path": "app.py", "old_string": "not-there", "new_string": "x"},
    )
    assert missing["ok"] is False


def test_goal_restricts_write_to_named_path(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    workspace = tmp_path / "restricted-workspace"
    service.ensure_project("restricted", workspace)
    thread_id = service.create_thread(
        project_name="restricted",
        title="exact file",
        goal=(
            "Create docs/only.md with content ok. "
            "Do not modify any other file."
        ),
    )
    with pytest.raises(ToolError):
        execute_tool(
            service,
            thread_id,
            None,
            "fs_write",
            {"path": "only.md", "content": "ok"},
        )
    result = execute_tool(
        service,
        thread_id,
        None,
        "fs_write",
        {"path": "docs/only.md", "content": "ok"},
    )
    assert result["ok"] is True
    assert (workspace / "docs" / "only.md").read_text(encoding="utf-8") == "ok"


def test_fs_edit_requires_unique_match(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    thread_id, workspace = _thread(service, settings, tmp_path)
    (workspace / "dup.py").write_text("x = 1\nx = 1\n", encoding="utf-8")
    result = execute_tool(
        service,
        thread_id,
        None,
        "fs_edit",
        {"path": "dup.py", "old_string": "x = 1", "new_string": "x = 2"},
    )
    assert result["ok"] is False
    assert "not unique" in result["error"]
