from __future__ import annotations

from pathlib import Path

from lofri.config import Settings
from lofri.review import build_review_goal, create_review_thread
from lofri.service.thread_service import ThreadService


def test_review_goal_has_refs_and_focus() -> None:
    goal = build_review_goal("main", "feature", project="demo", focus="并发安全")
    assert "main...feature" in goal
    assert "review.md" in goal
    assert "并发安全" in goal
    assert "blocker" in goal


def test_create_review_thread(service: ThreadService, settings: Settings, tmp_path: Path) -> None:
    service.ensure_project("review", tmp_path / "review")
    thread_id = create_review_thread(
        service, project="review", base="main", head="feature", focus="错误处理"
    )
    thread = service.get_thread(thread_id)
    assert thread is not None
    assert thread["title"] == "PR review: main...feature"
    assert "main...feature" in thread["input_json"]
