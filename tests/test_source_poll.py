"""Source polling: proactive intake shares the webhook path and a durable cursor."""

from __future__ import annotations

import http.client
from pathlib import Path
from typing import Any

import pytest

from lofri.github import GitHubError, add_issue_comment, list_issues
from lofri.service.thread_service import ThreadService
from lofri.store.db import Database
from lofri.superagent import SuperagentService
from lofri.superagent.poller import SourcePoller
from lofri.superagent.router import RouterEngine

T0 = "2030-01-01T00:00:00.000Z"
T1 = "2030-01-01T00:05:00.000Z"
T2 = "2030-01-01T00:10:00.000Z"


class FakeGitHub:
    """Stands in for the GitHub read API; records the cursor it was handed."""

    def __init__(self) -> None:
        self.issues: list[dict[str, Any]] = []
        self.comments: dict[int, list[dict[str, Any]]] = {}
        self.pulls: dict[int, dict[str, Any]] = {}
        self.fail = False
        self.fail_pull = False
        self.calls: list[tuple[Any, ...]] = []

    def list_issues(self, *, repo: str, since: str | None = None, **_: Any) -> list[dict]:
        self.calls.append(("issues", repo, since))
        if self.fail:
            raise GitHubError("rate limited")
        return list(self.issues)

    def list_comments(
        self, *, repo: str, issue_number: int, since: str | None = None, **_: Any
    ) -> list[dict]:
        self.calls.append(("comments", repo, issue_number, since))
        if self.fail:
            raise GitHubError("rate limited")
        return list(self.comments.get(issue_number, []))

    def get_pull(self, *, repo: str, number: int, **_: Any) -> dict:
        self.calls.append(("pull", repo, number))
        if self.fail or self.fail_pull:
            raise GitHubError("rate limited")
        return dict(
            self.pulls.get(number, {"number": number, "state": "open", "merged": False})
        )


def _issue(number: int = 1, *, actor: str = "alice", body: str = "please fix") -> dict:
    return {
        "id": 1000 + number,
        "number": number,
        "title": f"Issue #{number}",
        "body": body,
        "user": {"login": actor},
        "updated_at": T0,
    }


def _comment(comment_id: int, *, actor: str = "alice", body: str = "ping") -> dict:
    return {
        "id": comment_id,
        "body": body,
        "user": {"login": actor},
        "updated_at": T1,
    }


@pytest.fixture()
def sa(db: Database, service: ThreadService) -> SuperagentService:
    return SuperagentService(db, service)


def _source(
    sa: SuperagentService,
    service: ThreadService,
    tmp_path: Path,
    *,
    allowed: list[str] | None = None,
    poll: bool = True,
) -> str:
    service.ensure_project("demo", tmp_path / "workspace")
    policy = sa.create_policy("observe", [])
    source_id = sa.create_source(
        "github",
        "owner/repo",
        {
            "repo": "owner/repo",
            "project": "demo",
            "channel_dry_run": True,
            "reply": False,
            "poll": poll,
        },
    )
    sa.set_source_policy(source_id, policy, allowed=allowed if allowed is not None else ["alice"])
    return source_id


def _poller(sa: SuperagentService, service: ThreadService, fake: FakeGitHub) -> SourcePoller:
    return SourcePoller(
        sa,
        service,
        fetch_issues=fake.list_issues,
        fetch_comments=fake.list_comments,
        fetch_pull=fake.get_pull,
    )


def test_first_poll_establishes_baseline_without_backfill(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    source_id = _source(sa, service, tmp_path)
    fake = FakeGitHub()
    fake.issues = [_issue()]
    result = _poller(sa, service, fake).poll_source(source_id, now=T0)
    assert result["baseline"] == T0
    assert result["ingested"] == 0
    assert fake.calls == []
    assert sa.get_source(source_id)["read_position"] == T0
    assert sa.list_tickets() == []


def test_poll_ingests_new_issue_and_advances_cursor(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    source_id = _source(sa, service, tmp_path)
    fake = FakeGitHub()
    fake.issues = [_issue()]
    poller = _poller(sa, service, fake)
    poller.poll_source(source_id, now=T0)
    result = poller.poll_source(source_id, now=T1)
    assert result["ok"] is True
    assert result["ingested"] == 1
    assert len(sa.list_tickets()) == 1
    assert sa.get_source(source_id)["read_position"] == T1
    assert fake.calls[0] == ("issues", "owner/repo", T0)


def test_poll_comment_resumes_ended_ticket(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    source_id = _source(sa, service, tmp_path)
    fake = FakeGitHub()
    fake.issues = [_issue()]
    poller = _poller(sa, service, fake)
    poller.poll_source(source_id, now=T0)
    poller.poll_source(source_id, now=T1)
    ticket_id = str(sa.list_tickets()[0]["id"])
    assignment_id = str(sa.ticket_detail(ticket_id)["assignments"][0]["id"])
    sa.report(assignment_id, kind="ready", summary="done")
    assert sa.get_ticket(ticket_id)["state"] == "ended"

    fake.comments[1] = [_comment(5, body="please also handle the edge case")]
    result = poller.poll_source(source_id, now=T2)
    assert result["ok"] is True
    ticket = sa.get_ticket(ticket_id)
    assert ticket["state"] == "open"
    inputs = RouterEngine(sa.db, sa).list_inputs(ticket_id)
    assert any(
        "please also handle the edge case" in str(item["payload"].get("body"))
        for item in inputs
    )


def test_failed_poll_keeps_cursor_and_retries_same_window(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    source_id = _source(sa, service, tmp_path)
    fake = FakeGitHub()
    fake.issues = [_issue()]
    poller = _poller(sa, service, fake)
    poller.poll_source(source_id, now=T0)
    fake.fail = True
    failed = poller.poll_source(source_id, now=T1)
    assert failed["ok"] is False
    assert sa.get_source(source_id)["read_position"] == T0
    assert sa.list_tickets() == []

    fake.fail = False
    fake.calls.clear()
    retried = poller.poll_source(source_id, now=T1)
    assert retried["ok"] is True
    assert fake.calls[0] == ("issues", "owner/repo", T0)
    assert len(sa.list_tickets()) == 1


def test_repeated_poll_of_same_comment_is_idempotent(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    source_id = _source(sa, service, tmp_path)
    fake = FakeGitHub()
    fake.issues = [_issue()]
    fake.comments[1] = [_comment(5, body="one comment")]
    poller = _poller(sa, service, fake)
    poller.poll_source(source_id, now=T0)
    first = poller.poll_source(source_id, now=T1)
    assert first["ingested"] == 2
    ticket_id = str(sa.list_tickets()[0]["id"])
    inputs_before = RouterEngine(sa.db, sa).list_inputs(ticket_id)

    second = poller.poll_source(source_id, now=T2)
    assert second["ingested"] == 0
    assert all(item.get("duplicate") for item in second["results"])
    assert len(sa.list_tickets()) == 1
    assert RouterEngine(sa.db, sa).list_inputs(ticket_id) == inputs_before


def test_poll_still_refuses_non_allowlisted_actor(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    source_id = _source(sa, service, tmp_path, allowed=["alice"])
    fake = FakeGitHub()
    fake.issues = [_issue(actor="mallory")]
    poller = _poller(sa, service, fake)
    poller.poll_source(source_id, now=T0)
    result = poller.poll_source(source_id, now=T1)
    assert result["ok"] is True
    assert sa.list_tickets() == []
    assert any(item.get("ignored") for item in result["results"])


def test_poll_all_only_polls_enabled_sources(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    _source(sa, service, tmp_path, poll=False)
    fake = FakeGitHub()
    assert _poller(sa, service, fake).poll_all(now=T0) == []
    assert fake.calls == []


def _open_pr_ticket(
    sa: SuperagentService,
    service: ThreadService,
    tmp_path: Path,
    fake: FakeGitHub,
    *,
    number: int = 7,
) -> tuple[str, str, SourcePoller]:
    """Ingest an issue, then attach the PR the executor would have opened."""
    source_id = _source(sa, service, tmp_path)
    fake.issues = [_issue()]
    poller = _poller(sa, service, fake)
    poller.poll_source(source_id, now=T0)
    poller.poll_source(source_id, now=T1)
    ticket_id = str(sa.list_tickets()[0]["id"])
    sa.link_pull_request(ticket_id, repo_name="owner/repo", number=number)
    return source_id, ticket_id, poller


def _pr_events(result: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for item in result["results"] if "pull_request" in item]


def test_poll_detects_merged_pr_and_ends_ticket(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    fake = FakeGitHub()
    source_id, ticket_id, poller = _open_pr_ticket(sa, service, tmp_path, fake)
    fake.pulls[7] = {"number": 7, "state": "closed", "merged": True}

    result = poller.poll_source(source_id, now=T2)
    assert result["ok"] is True
    ticket = sa.get_ticket(ticket_id)
    assert ticket["state"] == "ended"
    assert ticket["outcome"] == "pr_merged"
    assert _pr_events(result)[0]["pull_request"]["outcome"] == "pr_merged"
    assert sa.open_pull_requests("owner/repo") == []
    assert sa.get_source(source_id)["read_position"] == T2


def test_poll_detects_closed_unmerged_pr(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    fake = FakeGitHub()
    source_id, ticket_id, poller = _open_pr_ticket(sa, service, tmp_path, fake)
    fake.pulls[7] = {"number": 7, "state": "closed", "merged": False}

    result = poller.poll_source(source_id, now=T2)
    assert result["ok"] is True
    assert sa.get_ticket(ticket_id)["outcome"] == "pr_closed"
    assert _pr_events(result)[0]["action"] == "closed"


def test_poll_leaves_ticket_open_while_pr_is_open(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    fake = FakeGitHub()
    source_id, ticket_id, poller = _open_pr_ticket(sa, service, tmp_path, fake)

    result = poller.poll_source(source_id, now=T2)
    assert result["ok"] is True
    assert ("pull", "owner/repo", 7) in fake.calls
    assert _pr_events(result) == []
    assert sa.get_ticket(ticket_id)["state"] == "open"
    assert len(sa.open_pull_requests("owner/repo")) == 1


def test_failed_pr_read_keeps_cursor_and_retries(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    fake = FakeGitHub()
    source_id, ticket_id, poller = _open_pr_ticket(sa, service, tmp_path, fake)
    fake.pulls[7] = {"number": 7, "state": "closed", "merged": True}
    fake.fail_pull = True

    failed = poller.poll_source(source_id, now=T2)
    assert failed["ok"] is False
    assert sa.get_source(source_id)["read_position"] == T1
    assert sa.get_ticket(ticket_id)["state"] == "open"

    fake.fail_pull = False
    retried = poller.poll_source(source_id, now=T2)
    assert retried["ok"] is True
    assert sa.get_ticket(ticket_id)["outcome"] == "pr_merged"


def test_repeated_poll_does_not_re_close_the_ticket(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    fake = FakeGitHub()
    source_id, ticket_id, poller = _open_pr_ticket(sa, service, tmp_path, fake)
    fake.pulls[7] = {"number": 7, "state": "closed", "merged": True}
    poller.poll_source(source_id, now=T2)
    fake.calls.clear()

    again = poller.poll_source(source_id, now=T2)
    assert again["ok"] is True
    assert _pr_events(again) == []
    assert not any(call[0] == "pull" for call in fake.calls)
    detail = sa.ticket_detail(ticket_id)
    assert detail["ticket"]["outcome"] == "pr_merged"
    assert sum(1 for e in detail["events"] if e["type"] == "ticket.pr_closed") == 1


def test_poll_without_open_prs_makes_no_pr_calls(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    source_id = _source(sa, service, tmp_path)
    fake = FakeGitHub()
    fake.issues = [_issue()]
    poller = _poller(sa, service, fake)
    poller.poll_source(source_id, now=T0)
    fake.calls.clear()

    assert poller.poll_source(source_id, now=T1)["ok"] is True
    assert not any(call[0] == "pull" for call in fake.calls)


class _TruncatedResponse:
    """A real GitHub read can end mid-body; read() then raises IncompleteRead."""

    def __enter__(self) -> _TruncatedResponse:
        return self

    def __exit__(self, *_exc: object) -> bool:
        return False

    def read(self) -> bytes:
        raise http.client.IncompleteRead(b"partial", 4096)


def test_truncated_github_body_stays_fail_closed(
    sa: SuperagentService,
    service: ThreadService,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_id = _source(sa, service, tmp_path)
    poller = SourcePoller(sa, service)
    assert poller.poll_source(source_id, now=T0)["baseline"] == T0
    monkeypatch.setattr(
        "lofri.github.urllib.request.urlopen", lambda *_a, **_k: _TruncatedResponse()
    )

    with pytest.raises(GitHubError):
        list_issues(repo="owner/repo", since=T0)
    with pytest.raises(GitHubError):
        add_issue_comment(
            repo="owner/repo", issue_number=1, body="x", token="t", dry_run=False
        )

    failed = poller.poll_source(source_id, now=T1)
    assert failed["ok"] is False
    assert "IncompleteRead" in failed["error"]
    assert sa.get_source(source_id)["read_position"] == T0
    assert sa.list_tickets() == []