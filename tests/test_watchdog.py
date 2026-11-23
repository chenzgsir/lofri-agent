"""The external watchdog only reads durable state and reports what is stuck."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from lofri.service.thread_service import ThreadService
from lofri.store import repo_router
from lofri.store import repo_superagent as repo
from lofri.store.db import Database
from lofri.superagent import SuperagentService
from lofri.superagent.router import RouterEngine
from lofri.superagent.watchdog import Watchdog

T0 = "2030-01-01T00:00:00.000Z"


def _at(seconds: float) -> str:
    start = datetime.fromisoformat(T0.replace("Z", "+00:00"))
    return (
        (start + timedelta(seconds=seconds))
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


@pytest.fixture()
def sa(db: Database, service: ThreadService) -> SuperagentService:
    return SuperagentService(db, service)


def _ticket(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> tuple[str, str]:
    service.ensure_project("demo", tmp_path / "workspace")
    policy = sa.create_policy("observe", [])
    source_id = sa.create_source(
        "github", "owner/repo", {"repo": "owner/repo", "channel_dry_run": True}
    )
    sa.set_source_policy(source_id, policy, allowed=["alice"])
    thread_id = sa.create_thread(source_id, "owner/repo#1", "Issue #1")
    trigger_id = sa.ingest_trigger(
        thread_id,
        external_id="e1",
        kind="issues",
        actor="alice",
        payload={
            "title": "Fix",
            "body": "please fix",
            "repo": "owner/repo",
            "number": 1,
        },
    )["trigger_id"]
    return str(sa.evaluate(trigger_id)["ticket_id"]), trigger_id


def _kinds(report: dict) -> set[str]:
    return {str(item["kind"]) for item in report["findings"]}


def _restamp(sa: SuperagentService, ticket_id: str, stage: str, *, now: str) -> None:
    with sa.db.transaction() as conn:
        repo.update_ticket(
            conn,
            ticket_id,
            state="open",
            stage=stage,
            outcome=None,
            ended_at=None,
            now=now,
        )


def test_fresh_state_is_healthy(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    _ticket(sa, service, tmp_path)
    report = Watchdog(sa.db).inspect()
    assert report["healthy"] is True
    assert report["findings"] == []


def test_failed_effect_is_reported(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    _ticket(sa, service, tmp_path)
    with sa.db.transaction() as conn:
        effect_id = repo_router.enqueue_effect(
            conn, kind="delivery", key="input:missing", payload={"ticket_id": "t"}
        )
        repo_router.mark_effect(conn, effect_id, state="failed", error="channel down")
    report = Watchdog(sa.db).inspect()
    assert report["healthy"] is False
    finding = report["findings"][0]
    assert finding["kind"] == "effect_failed"
    assert finding["effect_id"] == effect_id
    assert finding["detail"] == "channel down"


def test_pending_effect_past_due_is_stuck(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    ticket_id, _trigger_id = _ticket(sa, service, tmp_path)
    _restamp(sa, ticket_id, "working/queued", now=T0)
    with sa.db.transaction() as conn:
        repo_router.enqueue_effect(
            conn, kind="delivery", key="input:late", payload={}, due_at=T0
        )
    watchdog = Watchdog(sa.db)
    assert watchdog.inspect(now=_at(60))["healthy"] is True
    report = watchdog.inspect(now=_at(400))
    assert _kinds(report) == {"effect_stuck"}
    assert report["findings"][0]["age_seconds"] == 400.0


def test_person_waiting_ticket_is_reported(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    ticket_id, _trigger_id = _ticket(sa, service, tmp_path)
    sa.create_attention(ticket_id, "which branch?")
    _restamp(sa, ticket_id, "person/answer", now=T0)
    watchdog = Watchdog(sa.db)
    assert watchdog.inspect(now=_at(60))["healthy"] is True
    report = watchdog.inspect(now=_at(7200))
    assert _kinds(report) == {"person_waiting"}
    finding = report["findings"][0]
    assert finding["ticket_id"] == ticket_id
    assert finding["stage"] == "person/answer"


def test_working_ticket_without_assignment_is_reported(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    ticket_id, _trigger_id = _ticket(sa, service, tmp_path)
    report = Watchdog(sa.db).inspect(now=_at(1200))
    assert _kinds(report) == {"ticket_unassigned"}
    assert report["findings"][0]["ticket_id"] == ticket_id
    assert report["findings"][0]["stage"] == "working/queued"


def test_running_assignment_past_lease_is_stale(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    ticket_id, _trigger_id = _ticket(sa, service, tmp_path)
    assignment = sa.assign_ticket(ticket_id, project_name="demo")
    report = Watchdog(sa.db).inspect(now=_at(3600))
    assert "assignment_stale" in _kinds(report)
    finding = next(
        item for item in report["findings"] if item["kind"] == "assignment_stale"
    )
    assert finding["assignment_id"] == assignment["assignment_id"]
    assert finding["ticket_id"] == ticket_id


def test_expired_candidate_is_reported(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    _ticket_id, trigger_id = _ticket(sa, service, tmp_path)
    router = RouterEngine(sa.db, sa)
    candidate_id = str(router.enqueue_candidate(trigger_id, strength="explicit")["candidate_id"])
    router.deliver_candidate(candidate_id, timeout_seconds=60)
    router.expire_candidates(now=_at(3600))
    report = Watchdog(sa.db).inspect(now=_at(3600))
    assert "candidate_expired" in _kinds(report)
    finding = next(
        item for item in report["findings"] if item["kind"] == "candidate_expired"
    )
    assert finding["candidate_id"] == candidate_id


def test_watchdog_does_not_mutate_state(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    ticket_id, _trigger_id = _ticket(sa, service, tmp_path)
    sa.create_attention(ticket_id, "which branch?")
    watchdog = Watchdog(sa.db)
    before = sa.get_ticket(ticket_id)
    events_before = [dict(row) for row in repo.list_events(sa.db.conn, ticket_id=ticket_id)]
    watchdog.inspect(now=_at(7200))
    after = sa.get_ticket(ticket_id)
    assert dict(before) == dict(after)
    events_after = [dict(row) for row in repo.list_events(sa.db.conn, ticket_id=ticket_id)]
    assert events_after == events_before