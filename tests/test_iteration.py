"""Continuous iteration: stop conditions, approval safety and fault injection."""

from __future__ import annotations

import threading
from typing import Any

import pytest

from lofri.events.models import EventType
from lofri.service.iteration import IterationService
from lofri.service.thread_service import ThreadService
from lofri.store import repo_approvals, repo_events, repo_threads


@pytest.fixture()
def iteration(db: Any, service: ThreadService) -> IterationService:
    return IterationService(db, service)


def _thread(service: ThreadService, *, status: str) -> str:
    service.ensure_project("p", ".")
    thread_id = service.create_thread(
        project_name="p", title="iter", goal="keep working", budget_tokens=100, max_steps=10
    )
    assert service.claim(thread_id, "test")
    if status == "RUNNING":
        return thread_id
    if status == "WAITING_APPROVAL":
        service.transition(thread_id, "approval_required", actor="test")
        return thread_id
    service.transition(
        thread_id, {"SUSPENDED": "suspend", "COMPLETED": "complete"}[status], actor="test"
    )
    return thread_id


def _resuspend(service: ThreadService, thread_id: str) -> None:
    assert service.claim(thread_id, "test")
    service.transition(thread_id, "suspend", actor="test")


def _types(db: Any, thread_id: str) -> list[str]:
    return [
        event.type for event in repo_events.list_events(db.conn, thread_id=thread_id, limit=500)
    ]


def test_suspended_resumes_with_granted_budget(
    iteration: IterationService, service: ThreadService, db: Any
) -> None:
    thread_id = _thread(service, status="SUSPENDED")
    iteration.enable(thread_id, budget_increment_tokens=500, max_steps_increment=5)

    results = iteration.tick()

    assert results == [
        {
            "thread_id": thread_id,
            "action": "requeued",
            "from_status": "SUSPENDED",
            "iteration": 1,
        }
    ]
    thread = service.get_thread(thread_id)
    assert thread is not None
    assert thread["status"] == "PENDING"
    assert int(thread["budget_tokens"]) >= 600
    assert int(thread["max_steps"]) >= 15
    assert EventType.ITERATION_CONTINUED.value in _types(db, thread_id)
    state = iteration.status(thread_id)
    assert state["cumulative_tokens"] >= 500
    assert state["cumulative_usd"] == 0.0


def test_completed_is_requeued_and_ended_at_cleared(
    iteration: IterationService, service: ThreadService
) -> None:
    thread_id = _thread(service, status="COMPLETED")
    assert service.get_thread(thread_id)["ended_at"] is not None
    iteration.enable(thread_id, convergence_markers="CONVERGED")

    assert iteration.tick()[0]["action"] == "requeued"
    thread = service.get_thread(thread_id)
    assert thread is not None
    assert thread["status"] == "PENDING"
    assert thread["ended_at"] is None
    messages = service.list_messages(thread_id)
    assert any("CONVERGED" in (message["content"] or "") for message in messages)


def test_convergence_marker_stops_iteration(
    iteration: IterationService, service: ThreadService
) -> None:
    thread_id = _thread(service, status="SUSPENDED")
    with service.db.transaction() as conn:
        repo_threads.set_summary(conn, thread_id, "all done, CONVERGED")
    iteration.enable(thread_id, convergence_markers="CONVERGED")

    assert iteration.tick() == [
        {"thread_id": thread_id, "action": "stopped", "reason": "converged"}
    ]
    assert service.get_thread(thread_id)["status"] == "SUSPENDED"
    assert iteration.status(thread_id)["state"] == "stopped"


def test_pending_approval_is_counted_but_never_auto_approved(
    iteration: IterationService, service: ThreadService
) -> None:
    thread_id = _thread(service, status="WAITING_APPROVAL")
    with service.db.transaction() as conn:
        repo_approvals.create_approval(
            conn, thread_id=thread_id, tool_call_id="call-1", request={"tool": "shell_exec"}
        )
    iteration.enable(thread_id, max_iterations=3)

    first = iteration.tick()
    second = iteration.tick()
    assert first[0]["action"] == "awaiting_approval"
    assert second == []
    thread = service.get_thread(thread_id)
    assert thread is not None
    assert thread["status"] == "WAITING_APPROVAL"
    assert iteration.status(thread_id)["iteration"] == 1
    assert len(service.list_approvals(thread_id=thread_id, status="pending")) == 1


def test_max_iterations_and_cumulative_budget_stop(
    iteration: IterationService, service: ThreadService
) -> None:
    limited = _thread(service, status="SUSPENDED")
    iteration.enable(limited, max_iterations=1, budget_increment_tokens=100)
    assert iteration.tick()[0]["action"] == "requeued"
    _resuspend(service, limited)
    assert iteration.tick() == [
        {"thread_id": limited, "action": "stopped", "reason": "max_iterations"}
    ]

    capped = _thread(service, status="SUSPENDED")
    iteration.enable(
        capped, max_iterations=5, budget_increment_tokens=100, max_cumulative_tokens=50
    )
    assert iteration.tick() == [
        {"thread_id": capped, "action": "stopped", "reason": "cumulative_tokens"}
    ]


def test_zero_max_iterations_continues_until_budget_cap(
    iteration: IterationService, service: ThreadService
) -> None:
    thread_id = _thread(service, status="SUSPENDED")
    iteration.enable(
        thread_id,
        max_iterations=0,
        budget_increment_tokens=100,
        max_cumulative_tokens=600,
    )

    for expected in range(1, 7):
        assert iteration.tick()[0]["action"] == "requeued"
        assert iteration.status(thread_id)["iteration"] == expected
        _resuspend(service, thread_id)

    assert iteration.tick() == [
        {"thread_id": thread_id, "action": "stopped", "reason": "cumulative_tokens"}
    ]
    assert iteration.status(thread_id)["state"] == "stopped"


def test_reenable_updates_rule_without_resetting_usage(
    iteration: IterationService, service: ThreadService
) -> None:
    thread_id = _thread(service, status="SUSPENDED")
    iteration.enable(
        thread_id,
        max_iterations=1,
        budget_increment_tokens=100,
        max_cumulative_tokens=1000,
    )
    assert iteration.tick()[0]["action"] == "requeued"
    _resuspend(service, thread_id)

    updated = iteration.enable(
        thread_id,
        max_iterations=0,
        budget_increment_tokens=200,
        max_cumulative_tokens=500,
    )

    assert updated["max_iterations"] == 0
    assert updated["iteration"] == 1
    assert updated["cumulative_tokens"] == 100
    assert iteration.tick()[0]["action"] == "requeued"
    state = iteration.status(thread_id)
    assert state["iteration"] == 2
    assert state["cumulative_tokens"] == 300
    assert state["state"] == "active"


def test_no_progress_trips_circuit_breaker(
    iteration: IterationService, service: ThreadService
) -> None:
    thread_id = _thread(service, status="SUSPENDED")
    with service.db.transaction() as conn:
        repo_threads.set_last_step(conn, thread_id, 5)
    iteration.enable(thread_id, max_consecutive_failures=2)
    assert iteration.tick()[0]["action"] == "requeued"
    _resuspend(service, thread_id)

    first = iteration.tick()
    second = iteration.tick()
    assert first[0]["action"] == "failed" and first[0]["paused"] is False
    assert second[0]["action"] == "failed" and second[0]["paused"] is True
    state = iteration.status(thread_id)
    assert state["state"] == "paused"
    assert state["consecutive_failures"] == 2


def test_transient_llm_retries_do_not_trip_no_progress(
    iteration: IterationService, service: ThreadService, db: Any
) -> None:
    thread_id = _thread(service, status="SUSPENDED")
    with service.db.transaction() as conn:
        repo_threads.set_last_step(conn, thread_id, 5)
    iteration.enable(
        thread_id,
        max_iterations=0,
        budget_increment_tokens=100,
        max_steps_increment=0,
        max_consecutive_failures=1,
    )
    assert iteration.tick()[0]["action"] == "requeued"

    for owner in ("owner-1", "owner-2"):
        assert service.claim(thread_id, owner)
        service.suspend_transient_llm_failure(
            thread_id,
            owner=owner,
            reason="transient LLM request failed (RateLimitError); resume to retry",
            event_payload={
                "error_code": "llm_transient_exhausted",
                "retryable": True,
                "status_code": 429,
                "cause_type": "RateLimitError",
                "attempts": 3,
            },
            exit_code=-9,
        )
        assert iteration.tick()[0]["action"] == "requeued"

    state = iteration.status(thread_id)
    assert state["state"] == "active"
    assert state["iteration"] == 3
    assert state["consecutive_failures"] == 0
    events = repo_events.list_events(db.conn, thread_id=thread_id, limit=500)
    retries = [
        event
        for event in events
        if event.type == EventType.ITERATION_CONTINUED.value
        and event.payload.get("transient_llm_retry") is True
    ]
    assert len(retries) == 2


def test_stale_transient_error_does_not_hide_no_progress(
    iteration: IterationService, service: ThreadService, db: Any
) -> None:
    thread_id = _thread(service, status="SUSPENDED")
    with service.db.transaction() as conn:
        repo_threads.set_last_step(conn, thread_id, 5)
        repo_events.append_event(
            conn,
            thread_id=thread_id,
            type=EventType.LLM_ERROR,
            payload={"error_code": "llm_transient_exhausted", "retryable": True},
        )
    iteration.enable(thread_id, max_consecutive_failures=1)
    assert iteration.tick()[0]["action"] == "requeued"
    _resuspend(service, thread_id)

    result = iteration.tick()

    assert result[0]["action"] == "failed"
    assert result[0]["reason"] == "no_progress"
    assert result[0]["paused"] is True
    assert iteration.status(thread_id)["state"] == "paused"


def test_completed_without_new_steps_still_gets_continuation_prompt(
    iteration: IterationService, service: ThreadService
) -> None:
    thread_id = _thread(service, status="COMPLETED")
    with service.db.transaction() as conn:
        repo_threads.set_last_step(conn, thread_id, 5)
    iteration.enable(thread_id, max_iterations=0, max_consecutive_failures=2)
    assert iteration.tick()[0]["action"] == "requeued"

    assert service.claim(thread_id, "test")
    service.complete(thread_id, summary="round complete")
    result = iteration.tick()

    assert result[0]["action"] == "requeued"
    assert result[0]["iteration"] == 2
    state = iteration.status(thread_id)
    assert state["state"] == "active"
    assert state["consecutive_failures"] == 0
    messages = service.list_messages(thread_id)
    assert sum("上一轮工作已结束" in (message["content"] or "") for message in messages) == 2


def test_concurrent_ticks_yield_exactly_one_continuation(
    iteration: IterationService, service: ThreadService
) -> None:
    thread_id = _thread(service, status="SUSPENDED")
    iteration.enable(thread_id, budget_increment_tokens=100)
    barrier = threading.Barrier(2)
    results: list[list[dict[str, Any]]] = []

    def worker() -> None:
        barrier.wait()
        results.append(iteration.tick())

    workers = [threading.Thread(target=worker) for _ in range(2)]
    for worker_thread in workers:
        worker_thread.start()
    for worker_thread in workers:
        worker_thread.join(timeout=10)

    assert not any(worker_thread.is_alive() for worker_thread in workers)
    flattened = [item for batch in results for item in batch]
    assert len([item for item in flattened if item["action"] == "requeued"]) == 1
    assert iteration.status(thread_id)["iteration"] == 1
    assert service.get_thread(thread_id)["status"] == "PENDING"


def test_scheduler_tick_runs_iteration_before_dispatch(
    iteration: IterationService, service: ThreadService
) -> None:
    from lofri.scheduler.dispatch import Scheduler

    class FullManager:
        def active_count(self) -> int:
            return 2

    thread_id = _thread(service, status="SUSPENDED")
    iteration.enable(thread_id, budget_increment_tokens=100)
    scheduler = Scheduler(service, FullManager(), max_concurrent=2, iteration=iteration)

    started = scheduler.tick()

    assert started == []
    assert scheduler.iterations[0]["action"] == "requeued"
    assert service.get_thread(thread_id)["status"] == "PENDING"


def test_partial_rule_write_is_idempotent(
    iteration: IterationService, service: ThreadService, db: Any
) -> None:
    thread_id = _thread(service, status="SUSPENDED")
    first = iteration.enable(thread_id, max_iterations=4)
    second = iteration.enable(thread_id, max_iterations=4)
    assert first == second
    with service.db.transaction() as conn:
        rows = conn.execute(
            "SELECT COUNT(*) AS n FROM thread_iterations WHERE thread_id = ?", (thread_id,)
        ).fetchone()
    assert rows["n"] == 1
    assert EventType.ITERATION_ENABLED.value in _types(db, thread_id)
