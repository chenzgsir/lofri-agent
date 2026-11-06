from __future__ import annotations

from pathlib import Path

import pytest

from lofri.config import Settings
from lofri.github import (
    GitHubError,
    build_payload,
    create_pull_request,
    load_review,
    publish_review,
)
from lofri.service.thread_service import ThreadService
from lofri.tools.runtime import execute_tool


def _review_thread(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> str:
    workspace = tmp_path / "github-review"
    service.ensure_project("github-review", workspace)
    thread_id = service.create_thread(project_name="github-review", title="review", goal="review")
    execute_tool(
        service,
        thread_id,
        None,
        "review_submit",
        {
            "verdict": "request_changes",
            "summary": "one blocking issue",
            "comments": [
                {
                    "file": "calc.py",
                    "line": 3,
                    "severity": "blocker",
                    "message": "empty input crashes",
                    "suggestion": "raise ValueError",
                }
            ],
            "test_suggestions": ["add empty-input test"],
        },
    )
    return thread_id


def test_load_review_and_build_payload(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    thread_id = _review_thread(service, settings, tmp_path)
    review = load_review(service, thread_id)
    assert review["verdict"] == "request_changes"
    payload = build_payload(review)
    assert payload["event"] == "REQUEST_CHANGES"
    assert "one blocking issue" in payload["body"]
    assert "comments" not in payload

    inline = build_payload(review, inline=True)
    assert inline["comments"][0]["path"] == "calc.py"
    assert inline["comments"][0]["line"] == 3
    assert inline["comments"][0]["side"] == "RIGHT"


def test_publish_dry_run(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    thread_id = _review_thread(service, settings, tmp_path)
    result = publish_review(
        service, thread_id=thread_id, repo="owner/repo", pr_number=12, dry_run=True
    )
    assert result["ok"] is True
    assert result["dry_run"] is True
    assert result["event"] == "REQUEST_CHANGES"
    assert result["payload"]["event"] == "REQUEST_CHANGES"
    assert result["url"].endswith("/repos/owner/repo/pulls/12/reviews")


def test_publish_requires_token(
    service: ThreadService, settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread_id = _review_thread(service, settings, tmp_path)
    monkeypatch.setattr("lofri.github.github_token", lambda: None)
    with pytest.raises(GitHubError):
        publish_review(
            service, thread_id=thread_id, repo="owner/repo", pr_number=1, dry_run=False
        )


def test_publish_posts_payload(
    service: ThreadService, settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread_id = _review_thread(service, settings, tmp_path)
    captured: dict[str, object] = {}

    def fake_post(url: str, payload: dict, token: str, timeout_s: float) -> dict:
        captured.update(url=url, payload=payload, token=token)
        return {"id": 9, "state": "CHANGES_REQUESTED", "html_url": "https://x/9"}

    monkeypatch.setattr("lofri.github._post", fake_post)
    result = publish_review(
        service,
        thread_id=thread_id,
        repo="owner/repo",
        pr_number=7,
        token="secret-token",
        dry_run=False,
    )
    assert result["ok"] is True
    assert result["review_id"] == 9
    assert result["url"] == "https://x/9"
    assert captured["token"] == "secret-token"
    assert captured["url"].endswith("/pulls/7/reviews")


def test_publish_rejects_bad_repo(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    thread_id = _review_thread(service, settings, tmp_path)
    with pytest.raises(GitHubError):
        publish_review(service, thread_id=thread_id, repo="nope", pr_number=1, dry_run=True)


def test_publish_falls_back_to_comment_on_own_pr(
    service: ThreadService, settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread_id = _review_thread(service, settings, tmp_path)
    calls: list[dict] = []

    def fake_post(url: str, payload: dict, token: str, timeout_s: float) -> dict:
        calls.append(dict(payload))
        if len(calls) == 1:
            raise GitHubError(
                'GitHub API 422: {"message":"Unprocessable Entity",'
                '"errors":["Review Can not request changes on your own pull request"]}'
            )
        return {"id": 10, "state": "COMMENTED", "html_url": "https://x/10"}

    monkeypatch.setattr("lofri.github._post", fake_post)
    result = publish_review(
        service,
        thread_id=thread_id,
        repo="owner/repo",
        pr_number=4,
        token="secret-token",
        dry_run=False,
    )
    assert result["ok"] is True
    assert result["event"] == "COMMENT"
    assert result["fallback_event"] == "COMMENT"
    assert len(calls) == 2
    assert calls[0]["event"] == "REQUEST_CHANGES"
    assert calls[1]["event"] == "COMMENT"


def test_create_pull_request_dry_run() -> None:
    result = create_pull_request(
        repo="owner/repo",
        head="feature",
        base="main",
        title="Add feature",
        body="body",
        dry_run=True,
    )
    assert result["dry_run"] is True
    assert result["payload"]["head"] == "feature"
    assert result["url"].endswith("/repos/owner/repo/pulls")


def test_create_pull_request_posts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {}

    def fake_post(url: str, payload: dict, token: str, timeout_s: float) -> dict:
        captured.update(url=url, payload=payload)
        return {"number": 11, "state": "open", "html_url": "https://x/11"}

    monkeypatch.setattr("lofri.github._post", fake_post)
    result = create_pull_request(
        repo="owner/repo",
        head="feature",
        base="main",
        title="Add feature",
        token="secret",
        dry_run=False,
    )
    assert result["number"] == 11
    assert result["state"] == "open"
    assert captured["payload"]["title"] == "Add feature"
