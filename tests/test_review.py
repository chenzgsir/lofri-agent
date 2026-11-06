from __future__ import annotations

import json
from pathlib import Path

import pytest

from lofri.config import Settings
from lofri.review import build_review_goal, create_review_thread
from lofri.service.policy import evaluate
from lofri.service.thread_service import ThreadService
from lofri.tools.runtime import ToolError, execute_tool


def test_review_goal_has_refs_and_focus() -> None:
    goal = build_review_goal("main", "feature", project="demo", focus="并发安全")
    assert "main...feature" in goal
    assert "review_submit" in goal
    assert "并发安全" in goal
    assert "blocker" in goal
    assert evaluate("review_submit", {}).kind == "allow"


def test_create_review_thread(service: ThreadService, settings: Settings, tmp_path: Path) -> None:
    service.ensure_project("review", tmp_path / "review")
    thread_id = create_review_thread(
        service, project="review", base="main", head="feature", focus="错误处理"
    )
    thread = service.get_thread(thread_id)
    assert thread is not None
    assert thread["title"] == "PR review: main...feature"
    assert "main...feature" in thread["input_json"]


def test_review_submit_writes_structured_artifacts(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    workspace = tmp_path / "review-submit"
    service.ensure_project("review-submit", workspace)
    thread_id = service.create_thread(project_name="review-submit", title="r", goal="r")
    result = execute_tool(
        service,
        thread_id,
        None,
        "review_submit",
        {
            "verdict": "request_changes",
            "summary": "two issues",
            "comments": [
                {
                    "file": "calc.py",
                    "line": 7,
                    "severity": "major",
                    "message": "empty list divides by zero",
                    "suggestion": "raise ValueError",
                }
            ],
            "test_suggestions": ["add average([]) test"],
        },
    )
    assert result["ok"] is True
    assert result["comments"] == 1
    assert {item["name"] for item in result["artifacts"]} == {"review.json", "review.md"}
    assert (workspace / "review.json").is_file()
    assert (workspace / "review.md").is_file()
    payload = json.loads((workspace / "review.json").read_text(encoding="utf-8"))
    assert payload["verdict"] == "request_changes"
    assert payload["comments"][0]["severity"] == "major"
    artifacts = service.list_artifacts(thread_id)
    assert {row["name"] for row in artifacts} == {"review.json", "review.md"}


def test_review_submit_rejects_invalid_verdict(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    workspace = tmp_path / "review-invalid"
    service.ensure_project("review-invalid", workspace)
    thread_id = service.create_thread(project_name="review-invalid", title="r", goal="r")
    with pytest.raises(ToolError):
        execute_tool(
            service,
            thread_id,
            None,
            "review_submit",
            {"verdict": "ship_it", "summary": "x", "comments": []},
        )
