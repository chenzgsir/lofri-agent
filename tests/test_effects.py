"""Fault injection for the durable effect queue: retries, ordering, crash replay."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from lofri.github import GitHubError
from lofri.service.thread_service import ThreadService
from lofri.store import repo_router
from lofri.store.db import Database
from lofri.superagent import SuperagentService
from lofri.superagent.effects import EffectRunner
from lofri.superagent.router import RouterEngine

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
    return str(sa.evaluate(trigger_id)["ticket_id"]), thread_id


def _follow_up(sa: SuperagentService, thread_id: str, external_id: str, body: str) -> None:
    sa.ingest_trigger(
        thread_id,
        external_id=external_id,
        kind="issue_comment",
        actor="alice",
        payload={"title": "Follow-up", "body": body},
    )


def test_delivery_retries_with_backoff_then_succeeds(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    ticket_id, thread_id = _ticket(sa, service, tmp_path)
    sa.assign_ticket(ticket_id, project_name="demo")
    _follow_up(sa, thread_id, "e2", "first follow-up")
    router = RouterEngine(sa.db, sa)
    input_id = str(router.list_inputs(ticket_id)[0]["id"])

    calls: list[str] = []

    def deliver(ticket: str, delivered_input: str) -> None:
        calls.append(delivered_input)
        if len(calls) < 3:
            raise RuntimeError("executor busy")

    runner = EffectRunner(sa.db, router, launch=lambda thread: None, deliver=deliver)
    first = runner.run_due(now=T0)
    failed = [item for item in first if not item["ok"]]
    assert len(failed) == 1
    assert failed[0]["attempts"] == 1
    assert failed[0]["failed"] is False
    effect = router.list_effects(kind="delivery")[0]
    assert effect["state"] == "pending"
    assert effect["due_at"] == _at(2)

    assert runner.run_due(now=_at(1)) == []
    second = runner.run_due(now=_at(2))
    assert [item for item in second if not item["ok"]][0]["attempts"] == 2
    assert router.list_effects(kind="delivery")[0]["due_at"] == _at(6)

    third = runner.run_due(now=_at(6))
    assert all(item["ok"] for item in third), third
    assert calls == [input_id, input_id, input_id]
    assert router.list_inputs(ticket_id)[0]["delivered_at"]
    assert router.list_effects(kind="delivery")[0]["state"] == "done"


def test_three_consecutive_failures_raise_system_problem(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    ticket_id, thread_id = _ticket(sa, service, tmp_path)
    sa.assign_ticket(ticket_id, project_name="demo")
    _follow_up(sa, thread_id, "e2", "never delivered")
    router = RouterEngine(sa.db, sa)

    def deliver(ticket: str, input_id: str) -> None:
        raise RuntimeError("executor gone")

    runner = EffectRunner(sa.db, router, launch=lambda thread: None, deliver=deliver)
    runner.run_due(now=T0)
    runner.run_due(now=_at(2))
    third = runner.run_due(now=_at(6))
    failed = [item for item in third if not item["ok"]]
    assert len(failed) == 1
    assert failed[0]["attempts"] == 3
    assert failed[0]["failed"] is True
    assert router.list_effects(kind="delivery")[0]["state"] == "failed"
    events = sa.ticket_detail(ticket_id)["events"]
    problems = [item for item in events if item["type"] == "system.problem"]
    assert len(problems) == 1
    assert problems[0]["payload"]["error"] == "executor gone"
    assert router.list_inputs(ticket_id)[0]["delivered_at"] is None


def test_crash_between_side_effect_and_commit_redelivers(
    sa: SuperagentService,
    service: ThreadService,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ticket_id, thread_id = _ticket(sa, service, tmp_path)
    sa.assign_ticket(ticket_id, project_name="demo")
    _follow_up(sa, thread_id, "e2", "crash replay")
    router = RouterEngine(sa.db, sa)
    input_id = str(router.list_inputs(ticket_id)[0]["id"])

    calls: list[str] = []
    real_mark = repo_router.mark_input_delivered

    def deliver(ticket: str, delivered_input: str) -> None:
        calls.append(delivered_input)

    def killed(conn: object, marked_input: str) -> None:
        raise RuntimeError("kill -9 before commit")

    runner = EffectRunner(sa.db, router, launch=lambda thread: None, deliver=deliver)
    monkeypatch.setattr(repo_router, "mark_input_delivered", killed)
    first = runner.run_due(now=T0)
    assert [item for item in first if not item["ok"]]
    assert calls == [input_id]
    assert router.list_inputs(ticket_id)[0]["delivered_at"] is None
    assert router.list_effects(kind="delivery")[0]["state"] == "pending"

    monkeypatch.setattr(repo_router, "mark_input_delivered", real_mark)
    second = runner.run_due(now=_at(2))
    assert all(item["ok"] for item in second), second
    assert calls == [input_id, input_id]
    assert router.list_inputs(ticket_id)[0]["delivered_at"]


def test_inputs_are_delivered_in_order_per_ticket(
    sa: SuperagentService, service: ThreadService, tmp_path: Path
) -> None:
    ticket_id, thread_id = _ticket(sa, service, tmp_path)
    sa.assign_ticket(ticket_id, project_name="demo")
    _follow_up(sa, thread_id, "e2", "older")
    _follow_up(sa, thread_id, "e3", "newer")
    router = RouterEngine(sa.db, sa)
    inputs = router.list_inputs(ticket_id)
    assert [item["payload"]["body"] for item in inputs] == ["older", "newer"]

    # Make the newer Input's effect due first: ordering must still hold.
    older_input_id = str(inputs[0]["id"])
    older_effect = next(
        item
        for item in router.list_effects(kind="delivery")
        if item["payload"].get("input_id") == older_input_id
    )
    with sa.db.transaction() as conn:
        repo_router.defer_effect(conn, str(older_effect["id"]), due_at=_at(10))

    delivered: list[str] = []
    runner = EffectRunner(
        sa.db,
        router,
        launch=lambda thread: None,
        deliver=lambda ticket, input_id: delivered.append(input_id),
    )
    runner.run_due(now=T0)
    assert delivered == []
    for stamp in (_at(2), _at(10), _at(12), _at(20)):
        runner.run_due(now=stamp)
    assert delivered == [str(inputs[0]["id"]), str(inputs[1]["id"])]
    assert all(item["delivered_at"] for item in router.list_inputs(ticket_id))


def test_outbound_reply_retries_after_channel_failure(
    sa: SuperagentService,
    service: ThreadService,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ticket_id, _thread_id = _ticket(sa, service, tmp_path)

    def failing(**kwargs: object) -> dict:
        raise GitHubError("rate limited")

    monkeypatch.setattr("lofri.superagent.service.add_issue_comment", failing)
    with pytest.raises(GitHubError):
        sa.reply_ticket(ticket_id, "Router result")
    outbound = sa.list_outbound(ticket_id)[0]
    assert outbound["status"] == "pending"
    router = RouterEngine(sa.db, sa)
    assert router.list_effects(kind="outbound")[0]["state"] == "pending"

    sent: list[dict] = []

    def ok(**kwargs: object) -> dict:
        sent.append(dict(kwargs))
        return {"ok": True, "dry_run": True}

    monkeypatch.setattr("lofri.superagent.service.add_issue_comment", ok)
    runner = EffectRunner(sa.db, router, send_outbound=sa.send_outbound)
    results = runner.run_due(now=T0)
    assert all(item["ok"] for item in results), results
    assert sent and sent[0]["body"] == "Router result"
    assert sent[0]["issue_number"] == 1
    assert sa.list_outbound(ticket_id)[0]["status"] == "dry_run"
    assert router.list_effects(kind="outbound")[0]["state"] == "done"