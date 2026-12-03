from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from lofri.service.thread_service import ThreadService
from lofri.store import repo_router
from lofri.store.db import Database
from lofri.superagent import SuperagentService
from lofri.superagent.effects import EffectRunner
from lofri.superagent.router import RouterEngine


@pytest.fixture()
def router(db: Database, service: ThreadService) -> RouterEngine:
    return RouterEngine(db, SuperagentService(db, service))


def _trigger(
    router: RouterEngine, service: ThreadService, tmp_path: Path
) -> tuple[str, str]:
    service.ensure_project("demo", tmp_path / "workspace")
    policy = router.service.create_policy("observe", [])
    source_id = router.service.create_source("github", "router/repo")
    router.service.set_source_policy(source_id, policy, allowed=["alice", "bob"])
    thread_id = router.service.create_thread(source_id, "router/repo#1", "Router test")
    trigger_id = router.service.ingest_trigger(
        thread_id,
        external_id="router-1",
        kind="issues",
        actor="alice",
        payload={"title": "Router test", "body": "Please route this"},
    )["trigger_id"]
    return thread_id, trigger_id


def test_main_session_is_persistent(router: RouterEngine) -> None:
    first = router.ensure_main_session()
    second = router.ensure_main_session()
    assert first["id"] == second["id"]
    detail = router.main_session()
    assert detail["messages"][0]["role"] == "system"


def test_main_messages_read_latest_window_in_insertion_order(router: RouterEngine) -> None:
    with router.db.transaction() as conn:
        session_id = repo_router.create_main_session(conn)
        for index in range(205):
            repo_router.append_main_message(
                conn,
                session_id=session_id,
                role="user",
                content=f"message-{index}",
                now="2026-01-01T00:00:00.000Z",
            )
    latest = repo_router.list_main_messages(
        router.db.conn, session_id, limit=200, latest=True
    )
    assert [row["content"] for row in latest] == [
        f"message-{index}" for index in range(5, 205)
    ]
    earliest = repo_router.list_main_messages(router.db.conn, session_id, limit=5)
    assert [row["content"] for row in earliest] == [
        f"message-{index}" for index in range(5)
    ]


def test_candidate_queue_delivery_and_accept(
    router: RouterEngine, service: ThreadService, tmp_path: Path
) -> None:
    _thread_id, trigger_id = _trigger(router, service, tmp_path)
    queued = router.enqueue_candidate(trigger_id, strength="explicit")
    duplicate = router.enqueue_candidate(trigger_id, strength="explicit")
    assert queued["candidate_id"] == duplicate["candidate_id"]
    assert duplicate["created"] is False

    card = router.candidate_card(queued["candidate_id"])
    assert card["title"] == "Router test"
    assert card["text"] == "Please route this"

    delivered = router.deliver_candidate(queued["candidate_id"])
    assert delivered["state"] == "delivered"
    assert delivered["deadline"]

    result = router.route(
        queued["candidate_id"], kind="accept", reason="explicit request"
    )
    assert result["kind"] == "accept"
    assert result["ticket_id"]
    assert router.list_candidates()[0]["state"] == "decided"
    assert router.list_route_decisions()[0]["kind"] == "accept"
    assert router.service.list_tickets()[0]["id"] == result["ticket_id"]
    messages = router.main_session()["messages"]
    assert any(item.get("payload", {}).get("kind") == "candidate" for item in messages)


def test_route_ignore_and_batch(
    router: RouterEngine, service: ThreadService, tmp_path: Path
) -> None:
    _thread_id, trigger_id = _trigger(router, service, tmp_path)
    second = router.service.ingest_trigger(
        _thread_id,
        external_id="router-2",
        kind="issues",
        actor="bob",
        payload={"title": "Chatter", "body": "hello"},
    )["trigger_id"]
    first_candidate = router.enqueue_candidate(trigger_id, strength="explicit")
    second_candidate = router.enqueue_candidate(second, strength="inferred")
    results = router.route_batch(
        [
            {
                "candidate_id": first_candidate["candidate_id"],
                "kind": "ignore",
                "reason": "chatter",
            },
            {
                "candidate_id": second_candidate["candidate_id"],
                "kind": "ignore",
                "reason": "not work",
            },
        ]
    )
    assert [item["kind"] for item in results] == ["ignore", "ignore"]
    assert router.service.list_tickets() == []


def test_route_attach_adds_ticket_input(
    router: RouterEngine, service: ThreadService, tmp_path: Path
) -> None:
    thread_id, first_trigger = _trigger(router, service, tmp_path)
    ticket_id = router.service.evaluate(first_trigger)["ticket_id"]
    second_trigger = router.service.ingest_trigger(
        thread_id,
        external_id="router-attach",
        kind="issue_comment",
        actor="bob",
        payload={"title": "Follow-up", "body": "attach this"},
    )["trigger_id"]
    candidate = router.enqueue_candidate(second_trigger, strength="inferred")
    result = router.route(
        candidate["candidate_id"],
        kind="attach",
        ticket_id=ticket_id,
        note="follow-up",
    )
    assert result["kind"] == "attach"
    assert result["ticket_id"] == ticket_id
    inputs = router.list_inputs(ticket_id)
    assert inputs and inputs[-1]["trigger_id"] == second_trigger


def test_candidate_priority_order(
    router: RouterEngine, service: ThreadService, tmp_path: Path
) -> None:
    thread_id, low_trigger = _trigger(router, service, tmp_path)
    high_trigger = router.service.ingest_trigger(
        thread_id,
        external_id="priority-high",
        kind="issues",
        actor="alice",
        payload={"title": "High", "body": "urgent"},
    )["trigger_id"]
    router.enqueue_candidate(low_trigger, strength="explicit", priority=0)
    router.enqueue_candidate(high_trigger, strength="explicit", priority=9)
    queued = [item for item in router.list_candidates() if item["state"] == "queued"]
    assert queued[0]["trigger_id"] == high_trigger


def test_candidate_priority_ages(
    router: RouterEngine, service: ThreadService, tmp_path: Path
) -> None:
    thread_id, low_trigger = _trigger(router, service, tmp_path)
    high_trigger = router.service.ingest_trigger(
        thread_id,
        external_id="priority-aging",
        kind="issues",
        actor="alice",
        payload={"title": "High", "body": "new urgent"},
    )["trigger_id"]
    router.enqueue_candidate(
        low_trigger,
        strength="explicit",
        priority=0,
        now="2020-01-01T00:00:00.000Z",
    )
    router.enqueue_candidate(high_trigger, strength="explicit", priority=9)
    queued = [item for item in router.list_candidates() if item["state"] == "queued"]
    assert queued[0]["trigger_id"] == low_trigger
    assert queued[0]["effective_priority"] > 9


def test_effect_runner_launches_assignment(
    router: RouterEngine, service: ThreadService, tmp_path: Path
) -> None:
    _thread_id, trigger_id = _trigger(router, service, tmp_path)
    ticket_id = router.service.evaluate(trigger_id)["ticket_id"]
    assignment = router.service.assign_ticket(ticket_id, project_name="demo")
    launched: list[str] = []
    runner = EffectRunner(
        router.db,
        router,
        launch=lambda thread_id: launched.append(thread_id),
    )
    results = runner.run_due()
    assert results and results[-1]["ok"] is True
    assert launched == [assignment["executor_thread_id"]]
    assert not any(
        item["kind"] == "launch" for item in router.due_effects()
    )


def test_effect_runner_defers_launch_when_slots_full(
    router: RouterEngine, service: ThreadService, tmp_path: Path
) -> None:
    _thread_id, trigger_id = _trigger(router, service, tmp_path)
    ticket_id = router.service.evaluate(trigger_id)["ticket_id"]
    router.service.assign_ticket(ticket_id, project_name="demo")
    launched: list[str] = []
    runner = EffectRunner(
        router.db,
        router,
        launch=lambda thread_id: launched.append(thread_id),
        can_launch=lambda _thread_id: False,
    )
    results = runner.run_due()
    assert results and results[0]["deferred"] is True
    assert launched == []
    pending = router.list_effects(kind="launch", state="pending")
    assert pending and pending[0]["attempts"] == 0


def test_effect_runner_passes_thread_to_can_launch(
    router: RouterEngine, service: ThreadService, tmp_path: Path
) -> None:
    _thread_id, trigger_id = _trigger(router, service, tmp_path)
    ticket_id = router.service.evaluate(trigger_id)["ticket_id"]
    assignment = router.service.assign_ticket(ticket_id, project_name="demo")
    seen: list[str] = []
    runner = EffectRunner(
        router.db,
        router,
        launch=lambda _thread_id: None,
        can_launch=lambda thread_id: seen.append(thread_id) or False,
    )
    runner.run_due()
    assert seen == [assignment["executor_thread_id"]]


def test_effect_runner_delivers_input(
    router: RouterEngine, service: ThreadService, tmp_path: Path
) -> None:
    thread_id, first_trigger = _trigger(router, service, tmp_path)
    ticket_id = router.service.evaluate(first_trigger)["ticket_id"]
    router.service.assign_ticket(ticket_id, project_name="demo")
    second_trigger = router.service.ingest_trigger(
        thread_id,
        external_id="router-delivery",
        kind="issue_comment",
        actor="bob",
        payload={"title": "Input", "body": "deliver me"},
    )["trigger_id"]
    candidate = router.enqueue_candidate(second_trigger, strength="inferred")
    router.route(candidate["candidate_id"], kind="attach", ticket_id=ticket_id)
    delivered: list[tuple[str, str]] = []
    runner = EffectRunner(
        router.db,
        router,
        deliver=lambda tid, iid: delivered.append((tid, iid)),
    )
    runner.run_due()
    assert delivered
    assert router.list_inputs(ticket_id)[-1]["delivered_at"]


def test_delivery_and_idle_resume_launch_are_atomic(
    router: RouterEngine,
    service: ThreadService,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _thread_id, first_trigger = _trigger(router, service, tmp_path)
    ticket_id = router.service.evaluate(first_trigger)["ticket_id"]
    assignment = router.service.assign_ticket(ticket_id, project_name="demo")
    created = router.create_input(
        ticket_id, trigger_id=first_trigger, payload={"note": "wake the executor"}
    )
    input_id = str(created["id"])
    launched: list[str] = []
    runner = EffectRunner(
        router.db,
        router,
        launch=lambda executor_id: launched.append(executor_id),
        deliver=lambda _ticket, _input: assignment["executor_thread_id"],
    )
    original_enqueue = repo_router.enqueue_effect

    def fail_resume_enqueue(*args: Any, **kwargs: Any) -> str:
        if kwargs.get("kind") == "launch" and str(kwargs.get("key", "")).startswith(
            "resume:"
        ):
            raise RuntimeError("crash before resume launch commit")
        return original_enqueue(*args, **kwargs)

    with monkeypatch.context() as scoped:
        scoped.setattr(repo_router, "enqueue_effect", fail_resume_enqueue)
        results = runner.run_due()
    assert any(item["kind"] == "delivery" and not item["ok"] for item in results)
    attached = next(item for item in router.list_inputs(ticket_id) if item["id"] == input_id)
    assert attached["delivered_at"] is None
    assert router.list_effects(kind="launch", state="pending") == []
    launched.clear()

    runner.run_due(now="2099-01-01T00:00:00.000Z")
    attached = next(item for item in router.list_inputs(ticket_id) if item["id"] == input_id)
    assert attached["delivered_at"]
    pending = [
        item
        for item in router.list_effects(kind="launch", state="pending")
        if item["key"] == f"resume:{input_id}"
    ]
    assert len(pending) == 1
    assert pending[0]["key"] == f"resume:{input_id}"
    assert pending[0]["payload"]["executor_thread_id"] == assignment[
        "executor_thread_id"
    ]

    runner.run_due(now="2099-01-01T00:00:00.000Z")
    assert launched == [assignment["executor_thread_id"]]


def test_effect_runner_relays_report_to_main_session(
    router: RouterEngine, service: ThreadService, tmp_path: Path
) -> None:
    _thread_id, trigger_id = _trigger(router, service, tmp_path)
    ticket_id = router.service.evaluate(trigger_id)["ticket_id"]
    assignment = router.service.assign_ticket(ticket_id, project_name="demo")
    router.service.report(
        assignment["assignment_id"], kind="ready", summary="finished docs"
    )
    runner = EffectRunner(
        router.db,
        router,
        launch=lambda _thread_id: None,
    )
    runner.run_due()
    messages = router.main_session()["messages"]
    assert any("Worker report ready" in str(item.get("content")) for item in messages)


def test_effect_queue_and_inputs(
    router: RouterEngine, service: ThreadService, tmp_path: Path
) -> None:
    _thread_id, trigger_id = _trigger(router, service, tmp_path)
    ticket_id = router.service.evaluate(trigger_id)["ticket_id"]
    router.enqueue_effect(
        "launch",
        "ticket:1",
        {"ticket_id": ticket_id},
        due_at="2000-01-01T00:00:00.000Z",
    )
    due = router.due_effects(now="2099-01-01T00:00:00.000Z")
    assert due and due[0]["kind"] == "launch"
    created = router.create_input(ticket_id, trigger_id=trigger_id, payload={"x": 1})
    assert created["ticket_id"] == ticket_id


def test_delivered_candidate_expires_after_deadline(
    router: RouterEngine, service: ThreadService, tmp_path: Path
) -> None:
    _thread_id, trigger_id = _trigger(router, service, tmp_path)
    queued = router.enqueue_candidate(trigger_id, strength="explicit")
    candidate_id = str(queued["candidate_id"])
    router.deliver_candidate(candidate_id, timeout_seconds=60)
    assert router.expire_candidates() == []
    assert router.expire_candidates(now="2099-01-01T00:00:00.000Z") == [candidate_id]
    assert router.list_candidates()[0]["state"] == "expired"
    assert router.service.list_tickets() == []


def test_eval_failure_requeues_twice_then_unavailable(
    router: RouterEngine,
    service: ThreadService,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _thread_id, trigger_id = _trigger(router, service, tmp_path)
    queued = router.enqueue_candidate(trigger_id, strength="explicit")
    candidate_id = str(queued["candidate_id"])

    def timed_out(_trigger_id: str) -> dict:
        raise RuntimeError("eval timed out")

    monkeypatch.setattr(router.service, "evaluate_with_policy", timed_out)
    for _ in range(2):
        with pytest.raises(RuntimeError):
            router.auto_route(candidate_id)
        assert router.list_candidates()[0]["state"] == "queued"

    result = router.auto_route(candidate_id)
    assert result["unavailable"] is True
    assert result["kind"] == "ignore"
    assert result["ticket_id"] is None
    assert router.list_candidates()[0]["state"] == "decided"
    assert router.list_route_decisions()[0]["reason"] == "eval unavailable"
    assert router.service.list_tickets() == []
    messages = router.main_session()["messages"]
    assert any(item.get("content") == "Eval unavailable" for item in messages)
