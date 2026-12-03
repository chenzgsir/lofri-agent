from __future__ import annotations

from pathlib import Path

import pytest

from lofri.config import Settings
from lofri.service.thread_service import ThreadService
from lofri.tools.runtime import execute_tool


def _thread(service: ThreadService, settings: Settings, tmp_path: Path) -> str:
    service.ensure_project("office", settings.workspaces_dir / "office")
    return service.create_thread(
        project_name="office", title="office", goal="create a deck"
    )


def test_slides_create_is_one_tool_call(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    pytest.importorskip("pptx")
    thread_id = _thread(service, settings, tmp_path)
    result = execute_tool(
        service,
        thread_id,
        None,
        "slides_create",
        {
            "path": "slides/deck.pptx",
            "title": "Validation",
            "slides": [
                {"title": "One", "bullets": ["a", "b"]},
                {"title": "Two", "bullets": ["c"]},
            ],
        },
    )
    assert result["ok"] is True
    assert result["slides"] == 3  # cover + 2 content
    target = Path(settings.workspaces_dir) / "office" / "slides" / "deck.pptx"
    assert target.is_file()
    assert result["artifact_id"]
    artifacts = service.list_artifacts(thread_id)
    assert artifacts[-1]["rel_path"] == "slides/deck.pptx"


def test_doc_create_supports_tables(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    docx = pytest.importorskip("docx")
    thread_id = _thread(service, settings, tmp_path)
    result = execute_tool(
        service,
        thread_id,
        None,
        "doc_create",
        {
            "path": "docs/report.docx",
            "title": "Report",
            "sections": [
                {
                    "heading": "Summary",
                    "body": "Numbers below.",
                    "table": {
                        "headers": ["Metric", "Value"],
                        "rows": [["Users", "10"], ["Revenue", "99"]],
                    },
                }
            ],
        },
    )
    assert result["ok"] is True
    assert result["tables"] == 1
    target = Path(settings.workspaces_dir) / "office" / "docs" / "report.docx"
    document = docx.Document(str(target))
    assert len(document.tables) == 1
    table = document.tables[0]
    assert [cell.text for cell in table.rows[0].cells] == ["Metric", "Value"]
    assert [cell.text for cell in table.rows[2].cells] == ["Revenue", "99"]


def test_office_tools_do_not_use_shell(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    pytest.importorskip("pptx")
    thread_id = _thread(service, settings, tmp_path)
    result = execute_tool(
        service,
        thread_id,
        None,
        "slides_create",
        {
            "path": "one.pptx",
            "title": "One",
            "slides": [{"title": "Only", "bullets": []}],
        },
    )
    assert result["ok"] is True
    tool_messages = [
        item for item in service.list_messages(thread_id) if item["role"] == "tool"
    ]
    assert tool_messages == []
