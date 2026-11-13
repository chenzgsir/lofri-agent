from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from lofri.service.thread_service import ThreadService
from lofri.store.db import Database
from lofri.superagent import SuperagentService, TicketState
from lofri.superagent.github_source import handle_github_event
from lofri.superagent.router import RouterEngine


@pytest.fixture()
def sa(db: Database, service: ThreadService) -> SuperagentService:
    return SuperagentService(db, service)


def _source(sa: SuperagentService, service: ThreadService, tmp_path: Path) -> str:
    service.ensure_project("demo", tmp_path / "workspace")
    source_id = sa.create_source(
        "github",
        "owner/repo",
        {
            "repo": "owner/repo",
            "project": "demo",
            "channel_dry_run": True,
            "reply": True,
            "candidate_priority": 7,
        },
    )
    policy = sa.create_policy("observe", [])
    sa.set_source_policy(source_id, policy, allowed=["alice"], bots=[], admission={})
    return source_id


def _issue_payload(actor: str = "alice") -> dict:
    return {
        "action": "opened",
        "issue": {
            "id": 1001,
            "number": 7,
            "title": "Fix login",
            "body": "It fails on Safari",
            "html_url": "https://github.com/owner/repo/issues/7",
            "user": {"login": actor},
        },
        "repository": {"full_name": "owner/repo"},
    }


def test_issue_webhook_creates_ticket_assignment_and_reply(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    source_id = _source(sa, service, tmp_path)
    source = sa.get_source(source_id)
    result = handle_github_event(
        sa,
        service,
        source,
        _issue_payload(),
        event="issues",
        delivery_id="delivery-1",
    )
    assert result["ok"] is True
    assert result["ticket_id"]
    ticket = sa.get_ticket(str(result["ticket_id"]))
    assert ticket["state"] == TicketState.OPEN.value
    assert result["assignment"] is not None
    assert service.get_thread(result["assignment"]["executor_thread_id"]) is not None
    assert result["channel"]["dry_run"] is True
    assert "dry_run" in result["channel"]
    router = RouterEngine(service.db, sa)
    decisions = router.list_route_decisions()
    assert decisions and decisions[0]["kind"] == "accept"
    assert router.list_candidates()[0]["priority"] == 7
    assert router.main_session()["session"]["id"]


def test_issue_webhook_ignores_non_allowlisted_actor(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    source_id = _source(sa, service, tmp_path)
    source = sa.get_source(source_id)
    result = handle_github_event(
        sa,
        service,
        source,
        _issue_payload(actor="mallory"),
        event="issues",
        delivery_id="delivery-2",
    )
    assert result["ignored"] == "not admitted: mallory"
    assert sa.list_tickets() == []


def test_duplicate_delivery_does_not_create_second_ticket(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    source_id = _source(sa, service, tmp_path)
    source = sa.get_source(source_id)
    first = handle_github_event(
        sa, service, source, _issue_payload(), event="issues", delivery_id="delivery-3"
    )
    second = handle_github_event(
        sa, service, source, _issue_payload(), event="issues", delivery_id="delivery-3"
    )
    assert first["ticket_id"] == second["ticket_id"]
    assert len(sa.list_tickets()) == 1
    assert second["assignment"] is None


def test_duplicate_delivery_does_not_resume_ended_ticket(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    source_id = _source(sa, service, tmp_path)
    source = sa.get_source(source_id)
    first = handle_github_event(
        sa, service, source, _issue_payload(), event="issues", delivery_id="delivery-4"
    )
    ticket_id = str(first["ticket_id"])
    assignment = sa.ticket_detail(ticket_id)["assignments"][0]
    sa.report(str(assignment["id"]), kind="ready", summary="done")
    assert sa.get_ticket(ticket_id)["state"] == "ended"
    second = handle_github_event(
        sa, service, source, _issue_payload(), event="issues", delivery_id="delivery-4"
    )
    assert second["duplicate"] is True
    assert sa.get_ticket(ticket_id)["state"] == "ended"
    assert len(sa.ticket_detail(ticket_id)["assignments"]) == 1


def test_issue_comment_uses_same_thread(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    source_id = _source(sa, service, tmp_path)
    source = sa.get_source(source_id)
    first = handle_github_event(
        sa, service, source, _issue_payload(), event="issues", delivery_id="d-1"
    )
    comment = {
        "action": "created",
        "issue": _issue_payload()["issue"],
        "comment": {
            "id": 555,
            "body": "Also check Chrome",
            "user": {"login": "alice"},
        },
        "repository": {"full_name": "owner/repo"},
    }
    second = handle_github_event(
        sa, service, source, comment, event="issue_comment", delivery_id="d-2"
    )
    assert second["thread_id"] == first["thread_id"]
    assert second["ticket_id"] == first["ticket_id"]
    triggers = sa.list_triggers(first["thread_id"])
    assert len(triggers) == 2
    router = RouterEngine(service.db, sa)
    inputs = router.list_inputs(str(first["ticket_id"]))
    assert inputs and inputs[-1]["trigger_id"] == second["trigger_id"]


def test_pull_request_review_comment_creates_ticket(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    source_id = _source(sa, service, tmp_path)
    source = sa.get_source(source_id)
    payload = {
        "action": "created",
        "pull_request": {
            "number": 9,
            "title": "Refactor parser",
            "html_url": "https://github.com/owner/repo/pull/9",
        },
        "comment": {
            "id": 888,
            "body": "Please add a regression test",
            "user": {"login": "alice"},
        },
        "repository": {"full_name": "owner/repo"},
    }
    result = handle_github_event(
        sa,
        service,
        source,
        payload,
        event="pull_request_review_comment",
        delivery_id="prc-1",
    )
    assert result["ok"] is True
    assert result["ticket_id"]
    ticket = sa.get_ticket(result["ticket_id"])
    assert ticket["title"] == "Refactor parser"
    assert result["assignment"] is not None


def test_worktree_source_creates_isolated_executor_project(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.email=test@example.com",
            "-c",
            "user.name=Test",
            "commit",
            "-m",
            "init",
        ],
        check=True,
        capture_output=True,
    )
    source_id = sa.create_source(
        "github",
        "owner/worktree",
        {
            "repo": "owner/worktree",
            "repo_workspace": str(repo),
            "worktree_root": str(tmp_path / "trees"),
            "channel_dry_run": True,
        },
    )
    policy = sa.create_policy("observe", [])
    sa.set_source_policy(source_id, policy, allowed=["alice"])
    source = sa.get_source(source_id)
    payload = _issue_payload()
    payload["repository"] = {"full_name": "owner/worktree"}
    result = handle_github_event(
        sa, service, source, payload, event="issues", delivery_id="wt-1"
    )
    assert result["assignment"] is not None
    thread = service.get_thread(result["assignment"]["executor_thread_id"])
    assert thread is not None
    assert str(thread["workspace_dir"]).startswith(str(tmp_path / "trees"))
    branches = subprocess.run(
        ["git", "-C", str(repo), "branch", "--list", f"ticket/{result['ticket_id']}"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert branches.stdout.strip()

    comment = {
        "action": "created",
        "issue": payload["issue"],
        "comment": {
            "id": 777,
            "body": "Follow-up in worktree",
            "user": {"login": "alice"},
        },
        "repository": {"full_name": "owner/worktree"},
    }
    follow_up = handle_github_event(
        sa, service, source, comment, event="issue_comment", delivery_id="wt-2"
    )
    assert follow_up["ticket_id"] == result["ticket_id"]
    assert follow_up["assignment"] is None
