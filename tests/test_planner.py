from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from lofri.llm.client import LLMResponse, LLMUsage
from lofri.service.thread_service import ThreadService
from lofri.store import repo_superagent as sa_repo
from lofri.store.db import Database
from lofri.superagent.planner import GoalPlanner
from lofri.superagent.router import RouterEngine
from lofri.superagent.service import SuperagentService


class _PlannerLLM:
    def __init__(
        self,
        items: list[dict[str, str]],
        *,
        continue_work: bool = True,
        raise_on_plan: bool = False,
    ) -> None:
        self.items = items
        self.continue_work = continue_work
        self.raise_on_plan = raise_on_plan
        self.calls: list[str] = []

    def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> LLMResponse:
        name = str(tools[0]["function"]["name"])
        self.calls.append(name)
        if name == "submit_plan" and self.raise_on_plan:
            raise RuntimeError("simulated LLM failure")
        if name == "submit_plan":
            args: dict[str, Any] = {"items": self.items}
        else:
            args = {"continue": self.continue_work, "reason": "planner decision"}
        return LLMResponse(
            message={
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "call-1",
                        "type": "function",
                        "function": {
                            "name": name,
                            "arguments": json.dumps(args),
                        },
                    }
                ],
            },
            usage=LLMUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
        )


@pytest.fixture()
def env(db: Database, service: ThreadService, tmp_path: Path) -> dict[str, Any]:
    service.ensure_project("planner-proj", tmp_path / "workspace")
    sa = SuperagentService(db, service)
    policy = sa.create_policy("observe", [])
    source_id = sa.create_source("manual", "planner/source")
    sa.set_source_policy(source_id, policy, allowed=["alice"])
    return {"db": db, "sa": sa, "source_id": source_id, "service": service}


def _planner(env: dict[str, Any], llm: _PlannerLLM) -> GoalPlanner:
    sa: SuperagentService = env["sa"]
    return GoalPlanner(
        env["db"], sa, RouterEngine(env["db"], sa), llm=llm
    )


def _create_goal(planner: GoalPlanner, env: dict[str, Any], **overrides: Any) -> str:
    snapshot = planner.create_goal(
        "Improve docs",
        "Add a README and a regression test.",
        source_id=env["source_id"],
        actor=overrides.get("actor", "alice"),
        project="planner-proj",
        max_iterations=overrides.get("max_iterations", 2),
        max_items=overrides.get("max_items", 2),
    )
    return str(snapshot["goal"]["id"])


def test_goal_plan_creates_tickets_through_router_gate(env: dict[str, Any]) -> None:
    llm = _PlannerLLM(
        [
            {"title": "Write README", "detail": "Document setup.", "acceptance": "README exists"},
            {
                "title": "Add regression test",
                "detail": "Cover the planner.",
                "acceptance": "Test passes",
            },
        ]
    )
    planner = _planner(env, llm)
    goal_id = _create_goal(planner, env)
    result = planner.plan(goal_id)
    items = result["items"]
    assert len(items) == 2
    assert all(item["status"] == "running" and item["ticket_id"] for item in items)
    assert len(env["sa"].list_tickets()) == 2
    assert all(
        decision["kind"] == "accept"
        for decision in RouterEngine(env["db"], env["sa"]).list_route_decisions()
    )
    events = sa_repo.list_events(env["db"].conn, ticket_id=None, limit=500)
    assert any(event["type"] == "goal.created" for event in events)
    assert any(event["type"] == "goal.planned" for event in events)
    assert sum(1 for event in events if event["type"] == "goal.item.launched") == 2
    assert env["sa"].list_sources()[0]["name"] == "planner/source"


def test_nonallowlisted_actor_cannot_create_goal(env: dict[str, Any]) -> None:
    planner = _planner(env, _PlannerLLM([{"title": "x", "detail": "y"}]))
    with pytest.raises(ValueError, match="not allowlisted"):
        _create_goal(planner, env, actor="bob")
    assert env["sa"].list_tickets() == []


def test_long_cycle_iterates_until_converged(env: dict[str, Any]) -> None:
    llm = _PlannerLLM(
        [
            {"title": "First pass", "detail": "Do the work.", "acceptance": "Ready report"},
        ]
    )
    planner = _planner(env, llm)
    goal_id = _create_goal(planner, env, max_iterations=2, max_items=1)

    planner.plan(goal_id)
    assert len(env["sa"].list_tickets()) == 1
    for ticket in env["sa"].list_tickets():
        assignment = env["sa"].ticket_detail(ticket["id"])["assignments"][0]
        env["sa"].report(str(assignment["id"]), kind="ready", summary="first pass done")
    second = planner.pass_once(goal_id)
    assert second["goal"]["iteration"] == 2
    assert second["goal"]["status"] == "active"
    assert len(env["sa"].list_tickets()) == 2

    for ticket in env["sa"].list_tickets():
        detail = env["sa"].ticket_detail(ticket["id"])
        running = [
            item
            for item in detail["assignments"]
            if item["state"] == "running" and not any(
                report["kind"] == "ready"
                for report in detail["reports"]
                if report["assignment_id"] == item["id"]
            )
        ]
        for assignment in running:
            env["sa"].report(
                str(assignment["id"]), kind="ready", summary="second pass done"
            )
    final = planner.pass_once(goal_id)
    assert final["goal"]["status"] == "completed"
    assert len(env["sa"].list_tickets()) == 2
    events = sa_repo.list_events(env["db"].conn, ticket_id=None, limit=500)
    assert any(event["type"] == "goal.iteration.started" for event in events)
    assert any(event["type"] == "goal.completed" for event in events)


def test_failed_report_blocks_iteration(env: dict[str, Any]) -> None:
    llm = _PlannerLLM(
        [{"title": "Risky task", "detail": "May fail."}], continue_work=False
    )
    planner = _planner(env, llm)
    goal_id = _create_goal(planner, env, max_iterations=3, max_items=1)
    planner.plan(goal_id)
    ticket = env["sa"].list_tickets()[0]
    assignment = env["sa"].ticket_detail(ticket["id"])["assignments"][0]
    env["sa"].report(str(assignment["id"]), kind="failed", summary="tool missing")
    result = planner.pass_once(goal_id)
    assert result["items"][0]["status"] == "blocked"
    assert "tool missing" in result["items"][0]["evidence"]
    assert result["goal"]["status"] == "paused"
    assert len(env["sa"].list_tickets()) == 1


def test_blocked_item_converges_from_post_block_ready_report(env: dict[str, Any]) -> None:
    planner = _planner(env, _PlannerLLM([{"title": "Task", "detail": "Do it."}]))
    goal_id = _create_goal(planner, env, max_iterations=1, max_items=1)
    planner.plan(goal_id)
    ticket = env["sa"].list_tickets()[0]
    assignment = env["sa"].ticket_detail(ticket["id"])["assignments"][0]
    env["sa"].report(str(assignment["id"]), kind="blocked", summary="need access")
    paused = planner.pass_once(goal_id)
    assert paused["goal"]["status"] == "paused"
    assert paused["items"][0]["status"] == "blocked"

    retried = env["sa"].retry_ticket(
        ticket["id"], project_name="planner-proj", actor="person"
    )
    env["sa"].report(retried["assignment_id"], kind="ready", summary="access restored")
    results = planner.run_pass()
    recovered = next(item for item in results if item["goal"]["id"] == goal_id)
    assert recovered["goal"]["status"] == "completed"
    assert recovered["items"][0]["status"] == "done"
    assert '"report_kind": "ready"' in recovered["items"][0]["evidence"]
    events = sa_repo.list_events(env["db"].conn, ticket_id=None, limit=500)
    assert any(event["type"] == "goal.resumed" for event in events)
    assert any(event["type"] == "goal.item.finished" for event in events)


def test_latest_report_uses_insertion_order_when_timestamps_tie(
    env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    original_new_id = sa_repo.new_id
    report_ids = iter(["rpt_ZZZZZZZZZZZZZZZZZZZZZZZZZ", "rpt_AAAAAAAAAAAAAAAAAAAAAAAAA"])

    def tied_id(prefix: str) -> str:
        return next(report_ids) if prefix == "rpt" else original_new_id(prefix)

    monkeypatch.setattr(sa_repo, "new_id", tied_id)
    monkeypatch.setattr(sa_repo, "utcnow_iso", lambda: "2026-01-01T00:00:00.000000+00:00")
    planner = _planner(env, _PlannerLLM([{"title": "Task", "detail": "Do it."}]))
    goal_id = _create_goal(planner, env, max_iterations=1, max_items=1)
    planner.plan(goal_id)
    ticket = env["sa"].list_tickets()[0]
    assignment = env["sa"].ticket_detail(ticket["id"])["assignments"][0]

    env["sa"].report(str(assignment["id"]), kind="blocked", summary="need access")
    planner.pass_once(goal_id)
    retried = env["sa"].retry_ticket(ticket["id"], project_name="planner-proj")
    env["sa"].report(retried["assignment_id"], kind="ready", summary="access restored")

    recovered = planner.run_pass()
    snapshot = next(item for item in recovered if item["goal"]["id"] == goal_id)
    assert snapshot["goal"]["status"] == "completed"
    assert snapshot["items"][0]["status"] == "done"
    assert '"report_kind": "ready"' in snapshot["items"][0]["evidence"]


def test_manual_pause_is_not_auto_resumed(env: dict[str, Any]) -> None:
    planner = _planner(env, _PlannerLLM([{"title": "Task", "detail": "Do it."}]))
    goal_id = _create_goal(planner, env, max_iterations=2, max_items=1)
    planner.plan(goal_id)
    planner.pause_goal(goal_id)
    ticket = env["sa"].list_tickets()[0]
    assignment = env["sa"].ticket_detail(ticket["id"])["assignments"][0]
    env["sa"].report(str(assignment["id"]), kind="ready", summary="done")

    results = planner.run_pass()
    paused = next(item for item in results if item["goal"]["id"] == goal_id)
    assert paused["goal"]["status"] == "paused"
    assert paused["items"][0]["status"] == "done"

    planner.resume_goal(goal_id)
    resumed = planner.run_pass()
    active = next(item for item in resumed if item["goal"]["id"] == goal_id)
    assert active["goal"]["status"] == "active"
    assert active["goal"]["iteration"] == 2


def test_auto_resume_event_failure_rolls_back_and_retries(
    env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    planner = _planner(env, _PlannerLLM([{"title": "Task", "detail": "Do it."}]))
    goal_id = _create_goal(planner, env, max_iterations=1, max_items=1)
    planner.plan(goal_id)
    ticket = env["sa"].list_tickets()[0]
    assignment = env["sa"].ticket_detail(ticket["id"])["assignments"][0]
    env["sa"].report(str(assignment["id"]), kind="blocked", summary="need access")
    planner.pass_once(goal_id)
    retried = env["sa"].retry_ticket(ticket["id"], project_name="planner-proj")
    env["sa"].report(retried["assignment_id"], kind="ready", summary="recovered")

    original_add_event = sa_repo.add_event
    seen = {"resume": False}

    def fail_resume_event(conn: Any, **kwargs: Any) -> Any:
        if kwargs.get("type") == "goal.resumed" and not seen["resume"]:
            seen["resume"] = True
            raise RuntimeError("simulated crash before resume event commit")
        return original_add_event(conn, **kwargs)

    monkeypatch.setattr("lofri.superagent.planner.sa_repo.add_event", fail_resume_event)
    failed = planner.run_pass()
    snapshot = next(item for item in failed if item["goal_id"] == goal_id)
    assert "simulated crash" in snapshot["error"]
    assert planner.snapshot(goal_id)["goal"]["status"] == "paused"
    assert planner.snapshot(goal_id)["items"][0]["status"] == "done"

    monkeypatch.setattr("lofri.superagent.planner.sa_repo.add_event", original_add_event)
    recovered = planner.run_pass()
    snapshot = next(item for item in recovered if item["goal"]["id"] == goal_id)
    assert snapshot["goal"]["status"] == "completed"


def test_ready_report_is_recovered_from_blocked_item(env: dict[str, Any]) -> None:
    llm = _PlannerLLM([{"title": "Budgeted task", "detail": "May suspend."}])
    planner = _planner(env, llm)
    goal_id = _create_goal(planner, env, max_iterations=1, max_items=1)
    planner.plan(goal_id)
    ticket = env["sa"].list_tickets()[0]
    assignment = env["sa"].ticket_detail(ticket["id"])["assignments"][0]
    env["sa"].report(
        str(assignment["id"]), kind="blocked", summary="SUSPENDED at step budget"
    )
    blocked = planner.pass_once(goal_id)
    assert blocked["goal"]["status"] == "paused"
    assert blocked["items"][0]["status"] == "blocked"

    recovered = planner.pass_once(goal_id)
    assert recovered["goal"]["status"] == "paused"
    assert recovered["items"][0]["status"] == "blocked"

    with pytest.raises(ValueError, match="evidence is required"):
        planner.confirm_item_done(goal_id, str(blocked["items"][0]["id"]), evidence="")
    confirmed = planner.confirm_item_done(
        goal_id,
        str(blocked["items"][0]["id"]),
        evidence="notes/planner-e2e.md contains the ready section",
    )
    assert confirmed["items"][0]["status"] == "done"
    assert confirmed["goal"]["status"] == "paused"

    planner.resume_goal(goal_id)
    completed = planner.pass_once(goal_id)
    assert completed["goal"]["status"] == "completed"
    events = sa_repo.list_events(env["db"].conn, ticket_id=None, limit=500)
    assert any(event["type"] == "goal.item.confirmed" for event in events)
    assert any(event["type"] == "goal.completed" for event in events)


def test_partial_launch_recovers_without_duplicate_tickets(
    env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    planner = _planner(
        env,
        _PlannerLLM(
            [
                {"title": "Task A", "detail": "A"},
                {"title": "Task B", "detail": "B"},
            ]
        ),
    )
    goal_id = _create_goal(planner, env)
    original_route = planner.router.route
    calls = {"count": 0}

    def flaky_route(*args: Any, **kwargs: Any) -> Any:
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("simulated crash before ticket commit")
        return original_route(*args, **kwargs)

    monkeypatch.setattr(planner.router, "route", flaky_route)
    first = planner.plan(goal_id)
    assert len(env["sa"].list_tickets()) == 1
    assert any(item["status"] == "planned" for item in first["items"])

    monkeypatch.setattr(planner.router, "route", original_route)
    restarted = _planner(
        env,
        _PlannerLLM(
            [
                {"title": "Task A", "detail": "A"},
                {"title": "Task B", "detail": "B"},
            ]
        ),
    )
    recovered = restarted.pass_once(goal_id)
    assert len(env["sa"].list_tickets()) == 2
    assert all(item["status"] == "running" for item in recovered["items"])
    events = sa_repo.list_events(env["db"].conn, ticket_id=None, limit=500)
    assert any(event["type"] == "goal.item.retry_pending" for event in events)


def test_llm_failure_falls_back_without_losing_goal(env: dict[str, Any]) -> None:
    planner = _planner(env, _PlannerLLM([], raise_on_plan=True))
    goal_id = _create_goal(planner, env, max_items=1)
    result = planner.plan(goal_id)
    assert len(result["items"]) == 1
    assert result["items"][0]["status"] == "running"
    assert len(env["sa"].list_tickets()) == 1


def test_half_write_after_ticket_creation_recovers(
    env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    planner = _planner(env, _PlannerLLM([{"title": "Task", "detail": "D"}]))
    goal_id = _create_goal(planner, env, max_items=1)
    original_add_event = sa_repo.add_event
    seen = {"queued": False}

    def flaky_event(conn: Any, **kwargs: Any) -> Any:
        if kwargs.get("type") == "goal.item.queued" and not seen["queued"]:
            seen["queued"] = True
            raise RuntimeError("simulated crash before item state commit")
        return original_add_event(conn, **kwargs)

    monkeypatch.setattr("lofri.superagent.planner.sa_repo.add_event", flaky_event)
    first = planner.plan(goal_id)
    assert len(env["sa"].list_tickets()) == 1
    assert first["items"][0]["status"] == "planned"
    assert first["items"][0]["ticket_id"] == env["sa"].list_tickets()[0]["id"]

    monkeypatch.setattr("lofri.superagent.planner.sa_repo.add_event", original_add_event)
    recovered = planner.pass_once(goal_id)
    assert len(env["sa"].list_tickets()) == 1
    assert recovered["items"][0]["status"] == "running"
    assert recovered["items"][0]["ticket_id"] == env["sa"].list_tickets()[0]["id"]


def test_concurrent_plan_does_not_duplicate_tickets(env: dict[str, Any]) -> None:
    left = _planner(env, _PlannerLLM([{"title": "Variant A", "detail": "A"}]))
    right = _planner(env, _PlannerLLM([{"title": "Variant B", "detail": "B"}]))
    goal_id = _create_goal(left, env, max_items=1)
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda planner: planner.plan(goal_id), [left, right]))
    assert len(env["sa"].list_tickets()) == 1
    assert all(len(result["items"]) == 1 for result in results)
    final = left.snapshot(goal_id)
    assert final["items"][0]["status"] == "running"
    events = sa_repo.list_events(env["db"].conn, ticket_id=None, limit=500)
    assert not any(event["type"] == "goal.pass_error" for event in events)
