"""Persistent goal planner above the Superagent Router.

The Router keeps admission; the planner turns one goal into bounded ticket
iterations, watches executor reports, and decides whether another iteration is
warranted. Every state change shares a transaction with an append-only event.
"""

from __future__ import annotations

import json
import re
from typing import Any

from lofri.errors import NotFoundError
from lofri.llm.client import LLMClient
from lofri.store import repo_planner as repo
from lofri.store import repo_router as router_repo
from lofri.store import repo_superagent as sa_repo
from lofri.store.db import Database
from lofri.superagent.router import RouterEngine
from lofri.superagent.service import SuperagentService
from lofri.superagent.state import (
    GoalItemState,
    GoalState,
    goal_item_transition,
    goal_transition,
)
from lofri.timeutil import utcnow_iso

PLANNER_SYSTEM = (
    "You are the Goal Planner of a long-running agent system. Break the given "
    "goal into concrete, independently executable tasks. Each task becomes one "
    "ticket with its own executor session. Never commit, merge, or deploy. "
    "Never ask the user to choose; make a bounded decision from the evidence. "
    "Return only the submit_plan tool call."
)

SUBMIT_PLAN_TOOL = {
    "type": "function",
    "function": {
        "name": "submit_plan",
        "description": "Submit the next iteration's concrete task list.",
        "parameters": {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string", "maxLength": 200},
                            "detail": {"type": "string", "maxLength": 2000},
                            "acceptance": {"type": "string", "maxLength": 1000},
                        },
                        "required": ["title", "detail"],
                    },
                }
            },
            "required": ["items"],
        },
    },
}

DECIDE_TOOL = {
    "type": "function",
    "function": {
        "name": "decide_iteration",
        "description": "Decide whether another bounded iteration is worth running.",
        "parameters": {
            "type": "object",
            "properties": {
                "continue": {"type": "boolean"},
                "reason": {"type": "string", "maxLength": 500},
                "focus": {"type": "string", "maxLength": 1000},
            },
            "required": ["continue", "reason"],
        },
    },
}

class GateRefusedError(RuntimeError):
    """A planner task was refused by the same gate used for human requests."""


_TERMINAL_ITEM_STATES = {
    GoalItemState.DONE.value,
    GoalItemState.BLOCKED.value,
    GoalItemState.SKIPPED.value,
}
_ACTIVE_ITEM_STATES = {
    GoalItemState.PLANNED.value,
    GoalItemState.QUEUED.value,
    GoalItemState.RUNNING.value,
}


def _row(row: Any) -> dict[str, Any]:
    return dict(row) if row is not None else {}


def _tool_args(message: dict[str, Any], name: str) -> dict[str, Any] | None:
    for call in message.get("tool_calls") or []:
        function = call.get("function") or {}
        if function.get("name") != name:
            continue
        arguments = function.get("arguments")
        if isinstance(arguments, dict):
            return arguments
        try:
            return json.loads(arguments or "{}")
        except (TypeError, ValueError):
            return None
    content = message.get("content")
    if not isinstance(content, str):
        return None
    match = re.search(r"\{.*\}", content, re.S)
    if match is None:
        return None
    try:
        payload, _ = json.JSONDecoder().raw_decode(match.group(0))
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


class GoalPlanner:
    def __init__(
        self,
        db: Database,
        service: SuperagentService,
        router: RouterEngine,
        *,
        llm: LLMClient | None = None,
    ) -> None:
        self.db = db
        self.service = service
        self.router = router
        self.llm = llm

    # ------------------------------------------------------------------- events
    def _event(
        self, goal_id: str, event_type: str, payload: dict[str, Any], actor: str = "planner"
    ) -> None:
        sa_repo.add_event(
            self.db.conn,
            ticket_id=None,
            thread_id=None,
            type=event_type,
            actor=actor,
            payload={"goal_id": goal_id, **payload},
        )

    # -------------------------------------------------------------------- goals
    def create_goal(
        self,
        title: str,
        goal: str,
        *,
        source_id: str,
        actor: str,
        project: str,
        max_iterations: int = 3,
        max_items: int = 3,
    ) -> dict[str, Any]:
        title = title.strip()
        goal_text = goal.strip()
        if not title or not goal_text:
            raise ValueError("title and goal are required")
        if not 1 <= max_iterations <= 20:
            raise ValueError("max_iterations must be between 1 and 20")
        if not 1 <= max_items <= 10:
            raise ValueError("max_items must be between 1 and 10")
        if self.service.get_source(source_id) is None:
            raise NotFoundError(f"source not found: {source_id}")
        if self.service.threads.get_project_by_name(project) is None:
            raise NotFoundError(f"project not found: {project}")
        allowed = self.service.source_policy_detail(source_id).get("allowed") or []
        if actor not in allowed:
            raise ValueError(f"actor {actor} is not allowlisted for source {source_id}")
        with self.db.transaction() as conn:
            goal_id = repo.create_goal(
                conn,
                title=title,
                goal=goal_text,
                source_id=source_id,
                actor=actor,
                project=project,
                max_iterations=max_iterations,
                max_items=max_items,
            )
            self._event(
                goal_id,
                "goal.created",
                {
                    "title": title,
                    "actor": actor,
                    "source_id": source_id,
                    "project": project,
                    "max_iterations": max_iterations,
                    "max_items": max_items,
                },
            )
        return self.snapshot(goal_id)

    def list_goals(self, *, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        return [
            _row(row) for row in repo.list_goals(self.db.conn, status=status, limit=limit)
        ]

    def snapshot(self, goal_id: str) -> dict[str, Any]:
        row = repo.get_goal(self.db.conn, goal_id)
        if row is None:
            raise NotFoundError(f"goal not found: {goal_id}")
        goal = _row(row)
        return {
            "goal": goal,
            "items": [_row(item) for item in repo.list_items(self.db.conn, goal_id=goal_id)],
        }

    def pause_goal(self, goal_id: str) -> dict[str, Any]:
        goal = self._require_goal(goal_id)
        status = goal_transition(goal["status"], "pause").value
        with self.db.transaction() as conn:
            repo.update_goal(conn, goal_id, status=status)
            self._event(goal_id, "goal.paused", {"previous_status": goal["status"]})
        return self.snapshot(goal_id)

    def resume_goal(self, goal_id: str) -> dict[str, Any]:
        goal = self._require_goal(goal_id)
        status = goal_transition(goal["status"], "resume").value
        with self.db.transaction() as conn:
            repo.update_goal(conn, goal_id, status=status)
            self._event(goal_id, "goal.resumed", {"previous_status": goal["status"]})
        return self.snapshot(goal_id)

    def confirm_item_done(
        self, goal_id: str, item_id: str, *, evidence: str, actor: str = "person"
    ) -> dict[str, Any]:
        item = repo.get_item(self.db.conn, item_id)
        if item is None or str(item["goal_id"]) != goal_id:
            raise NotFoundError(f"goal item not found: {item_id}")
        if str(item["status"]) != GoalItemState.BLOCKED.value:
            raise ValueError("only a blocked goal item can be confirmed done")
        evidence = evidence.strip()
        if not evidence:
            raise ValueError("evidence is required to confirm a blocked item")
        with self.db.transaction() as conn:
            repo.update_item(
                conn,
                str(item["id"]),
                status=goal_item_transition(GoalItemState.BLOCKED, "done").value,
                evidence=evidence[:2000],
            )
            self._event(
                goal_id,
                "goal.item.confirmed",
                {
                    "item_id": str(item["id"]),
                    "ticket_id": item["ticket_id"],
                    "evidence": evidence[:1000],
                },
                actor=actor,
            )
        return self.snapshot(goal_id)

    def _require_goal(self, goal_id: str) -> dict[str, Any]:
        row = repo.get_goal(self.db.conn, goal_id)
        if row is None:
            raise NotFoundError(f"goal not found: {goal_id}")
        return _row(row)

    def _pause_reason(self, goal_id: str) -> str:
        row = sa_repo.latest_goal_event(
            self.db.conn, goal_id=goal_id, type="goal.paused"
        )
        if row is None:
            return ""
        try:
            payload = json.loads(row["payload_json"])
        except (TypeError, ValueError):
            return ""
        return str(payload.get("reason") or "")

    # -------------------------------------------------------------------- plans
    def _propose_items(self, goal: dict[str, Any], max_items: int) -> list[dict[str, str]]:
        previous = [
            {
                "title": item["title"],
                "status": item["status"],
                "evidence": item["evidence"],
            }
            for item in repo.list_items(self.db.conn, goal_id=goal["id"])
            if item["iteration"] < int(goal["iteration"])
        ][-max_items:]
        prompt = {
            "goal": goal["goal"],
            "title": goal["title"],
            "iteration": int(goal["iteration"]),
            "max_iterations": int(goal["max_iterations"]),
            "max_items": max_items,
            "previous_iterations": previous,
        }
        source = "deterministic"
        usage: dict[str, Any] = {}
        items: list[dict[str, str]] = []
        if self.llm is not None:
            try:
                response = self.llm.chat(
                    [
                        {"role": "system", "content": PLANNER_SYSTEM},
                        {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)},
                    ],
                    [SUBMIT_PLAN_TOOL],
                )
                args = _tool_args(response.message, "submit_plan") or {}
                source = "llm"
                usage = {
                    "prompt_tokens": response.usage.prompt_tokens,
                    "completion_tokens": response.usage.completion_tokens,
                    "total_tokens": response.usage.total_tokens,
                }
                for candidate in args.get("items") or []:
                    if not isinstance(candidate, dict):
                        continue
                    item_title = str(candidate.get("title") or "").strip()
                    detail = str(candidate.get("detail") or "").strip()
                    if not item_title or not detail:
                        continue
                    items.append(
                        {
                            "title": item_title[:200],
                            "detail": detail[:2000],
                            "acceptance": str(candidate.get("acceptance") or "")[:1000],
                        }
                    )
                    if len(items) >= max_items:
                        break
            except Exception as exc:
                source = f"llm-error: {type(exc).__name__}"
                items = []
        if not items:
            suffix = f" (iteration {goal['iteration']})"
            items = [
                {
                    "title": f"{goal['title']}{suffix}",
                    "detail": str(goal["goal"])[:2000],
                    "acceptance": "Report ready with concrete evidence of the result.",
                }
            ]
        with self.db.transaction():
            self._event(
                goal["id"],
                "goal.planned",
                {"iteration": goal["iteration"], "source": source, "usage": usage, "items": items},
            )
        return items

    def plan(self, goal_id: str) -> dict[str, Any]:
        goal = self._require_goal(goal_id)
        if goal["status"] != GoalState.ACTIVE.value:
            return self.snapshot(goal_id)
        existing = repo.list_items(
            self.db.conn, goal_id=goal_id, iteration=int(goal["iteration"])
        )
        if not existing:
            proposed = self._propose_items(goal, int(goal["max_items"]))
            with self.db.transaction() as conn:
                for seq, item in enumerate(proposed, start=1):
                    repo.create_item(
                        conn,
                        goal_id=goal_id,
                        iteration=int(goal["iteration"]),
                        seq=seq,
                        title=item["title"],
                        detail=item["detail"],
                        acceptance=item.get("acceptance", ""),
                    )
        return self.launch_items(goal_id)

    # ------------------------------------------------------------------ launch
    def launch_items(self, goal_id: str) -> dict[str, Any]:
        goal = self._require_goal(goal_id)
        iteration = int(goal["iteration"])
        launched: list[str] = []
        blocked: list[str] = []
        for item in repo.list_items(self.db.conn, goal_id=goal_id, iteration=iteration):
            status = str(item["status"])
            if status not in {GoalItemState.PLANNED.value, GoalItemState.QUEUED.value}:
                continue
            ticket_id = item["ticket_id"]
            try:
                if not ticket_id:
                    external_key = f"planner:{goal_id}:{iteration}:{item['seq']}"
                    thread_id = self.service.create_thread(
                        str(goal["source_id"]), external_key, str(item["title"])
                    )
                    ingest = self.service.ingest_trigger(
                        thread_id,
                        external_id=external_key,
                        kind="goal_plan",
                        actor=str(goal["actor"]),
                        payload={
                            "title": item["title"],
                            "body": item["detail"],
                            "acceptance": item["acceptance"],
                            "addressed": True,
                            "goal_id": goal_id,
                        },
                    )
                    candidate = self.router.enqueue_candidate(
                        str(ingest["trigger_id"]),
                        strength="explicit",
                        basis={"goal_id": goal_id, "item_id": item["id"]},
                        priority=10,
                    )
                    candidate_id = str(candidate["candidate_id"])
                    candidate_row = router_repo.get_candidate(self.db.conn, candidate_id)
                    if candidate_row is not None and candidate_row["state"] == "decided":
                        decision = router_repo.get_route_decision_for_candidate(
                            self.db.conn, candidate_id
                        )
                        ticket_id = (
                            str(decision["ticket_id"])
                            if decision is not None and decision["ticket_id"]
                            else None
                        )
                    else:
                        routed = self.router.route(
                            candidate_id,
                            kind="accept",
                            reason="goal planner: explicit task",
                        )
                        ticket_id = routed.get("ticket_id")
                    if not ticket_id:
                        raise GateRefusedError("gate refused task or no ticket was created")
                    with self.db.transaction() as conn:
                        repo.update_item(
                            conn,
                            str(item["id"]),
                            status=goal_item_transition(
                                GoalItemState.PLANNED, "queue"
                            ).value,
                            ticket_id=str(ticket_id),
                            evidence="ticket created through router gate",
                        )
                        self._event(
                            goal_id,
                            "goal.item.queued",
                            {"item_id": item["id"], "ticket_id": ticket_id},
                        )
                running = sa_repo.running_assignment(self.db.conn, str(ticket_id))
                if running is not None:
                    assignment = {
                        "assignment_id": str(running["id"]),
                        "executor_thread_id": running["executor_thread_id"],
                    }
                else:
                    assignment = self.service.retry_ticket(
                        str(ticket_id), project_name=str(goal["project"]), actor="planner"
                    )
                with self.db.transaction() as conn:
                    repo.update_item(
                        conn,
                        str(item["id"]),
                        status=goal_item_transition(
                            GoalItemState.QUEUED, "launch"
                        ).value,
                        ticket_id=str(ticket_id),
                        evidence=json.dumps(
                            {
                                "assignment_id": assignment["assignment_id"],
                                "executor_thread_id": assignment["executor_thread_id"],
                            }
                        ),
                    )
                    self._event(
                        goal_id,
                        "goal.item.launched",
                        {
                            "item_id": item["id"],
                            "ticket_id": ticket_id,
                            **assignment,
                        },
                    )
                launched.append(str(item["id"]))
            except Exception as exc:
                refused = isinstance(exc, GateRefusedError)
                with self.db.transaction() as conn:
                    current = repo.get_item(conn, str(item["id"]))
                    assert current is not None
                    evidence = str(exc)[:1000]
                    if refused and current["status"] == GoalItemState.PLANNED.value:
                        repo.update_item(
                            conn,
                            str(item["id"]),
                            status=goal_item_transition(
                                GoalItemState.PLANNED, "block"
                            ).value,
                            ticket_id=ticket_id,
                            evidence=evidence,
                        )
                    else:
                        repo.update_item(
                            conn,
                            str(item["id"]),
                            ticket_id=ticket_id,
                            evidence=evidence,
                        )
                    self._event(
                        goal_id,
                        "goal.item.blocked" if refused else "goal.item.retry_pending",
                        {"item_id": item["id"], "ticket_id": ticket_id, "error": evidence},
                    )
                blocked.append(str(item["id"]))
        with self.db.transaction() as conn:
            if launched:
                repo.update_goal(conn, goal_id, last_progress_at=utcnow_iso())
                self._event(goal_id, "goal.started", {"launched": launched, "blocked": blocked})
        return self.snapshot(goal_id)

    # -------------------------------------------------------------------- pass
    def _decide_next(self, goal: dict[str, Any], items: list[dict[str, Any]]) -> tuple[bool, str]:
        prompt = {
            "goal": goal["goal"],
            "iteration": int(goal["iteration"]),
            "max_iterations": int(goal["max_iterations"]),
            "results": [
                {
                    "title": item["title"],
                    "status": item["status"],
                    "evidence": item["evidence"],
                }
                for item in items
            ],
        }
        source = "deterministic"
        continue_work = int(goal["iteration"]) < int(goal["max_iterations"]) and any(
            item["status"] == GoalItemState.DONE.value for item in items
        )
        reason = "bounded iteration policy"
        focus = ""
        if self.llm is not None:
            try:
                response = self.llm.chat(
                    [
                        {"role": "system", "content": PLANNER_SYSTEM},
                        {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)},
                    ],
                    [DECIDE_TOOL],
                )
                args = _tool_args(response.message, "decide_iteration") or {}
                candidate = bool(args.get("continue", continue_work))
                if candidate and int(goal["iteration"]) >= int(goal["max_iterations"]):
                    candidate = False
                continue_work = candidate
                reason = str(args.get("reason") or reason)[:500]
                focus = str(args.get("focus") or "")[:1000]
                source = "llm"
            except Exception as exc:
                source = f"llm-error: {type(exc).__name__}"
        if focus:
            prompt["focus"] = focus
        with self.db.transaction():
            self._event(
                goal["id"],
                "goal.iteration.decided",
                {
                    "iteration": goal["iteration"],
                    "continue": continue_work,
                    "reason": reason,
                    "focus": focus,
                    "source": source,
                },
            )
        return continue_work, reason

    def _sync_items(self, goal_id: str, items: list[dict[str, Any]]) -> bool:
        changed = False
        for item in items:
            if item["status"] not in {
                GoalItemState.RUNNING.value,
                GoalItemState.BLOCKED.value,
            } or not item["ticket_id"]:
                continue
            detail = self.service.ticket_detail(str(item["ticket_id"]))
            ticket = detail["ticket"]
            reports = detail["reports"]
            latest = reports[-1] if reports else {}
            kind = str(latest.get("kind") or "")
            evidence = json.dumps(
                {
                    "ticket_state": ticket["state"],
                    "stage": ticket["stage"],
                    "outcome": ticket["outcome"],
                    "report_kind": kind,
                    "summary": str(latest.get("summary") or "")[:1000],
                },
                ensure_ascii=False,
            )
            trigger: str | None = None
            if kind in {"ready", "failed", "blocked"}:
                trigger = "done" if kind == "ready" else "block"
            elif ticket["state"] == "ended":
                trigger = "done" if ticket["outcome"] == "completed" else "block"
            elif ticket["stage"] in {"person/blocked", "person/failed", "person/review"}:
                trigger = "block"
            if trigger is None and item["status"] == GoalItemState.RUNNING.value:
                if evidence != item["evidence"]:
                    with self.db.transaction() as conn:
                        repo.update_item(conn, str(item["id"]), evidence=evidence)
                continue
            current = GoalItemState(item["status"])
            if current == GoalItemState.BLOCKED and trigger in {None, "block"}:
                if evidence != item["evidence"]:
                    with self.db.transaction() as conn:
                        repo.update_item(conn, str(item["id"]), evidence=evidence)
                continue
            if trigger is None:
                continue
            with self.db.transaction() as conn:
                repo.update_item(
                    conn,
                    str(item["id"]),
                    status=goal_item_transition(current, trigger).value,
                    evidence=evidence,
                )
                self._event(
                    goal_id,
                    "goal.item.finished" if trigger == "done" else "goal.item.blocked",
                    {"item_id": item["id"], "ticket_id": item["ticket_id"], "trigger": trigger},
                )
            changed = True
        return changed

    def _complete(self, goal: dict[str, Any], reason: str) -> None:
        with self.db.transaction() as conn:
            repo.update_goal(
                conn,
                str(goal["id"]),
                status=goal_transition(goal["status"], "complete").value,
            )
            self._event(goal["id"], "goal.completed", {"reason": reason})

    def pass_once(self, goal_id: str) -> dict[str, Any]:
        goal = self._require_goal(goal_id)
        if goal["status"] == GoalState.COMPLETED.value:
            return self.snapshot(goal_id)
        paused = goal["status"] == GoalState.PAUSED.value
        if not paused and goal["status"] != GoalState.ACTIVE.value:
            return self.snapshot(goal_id)
        items = [
            _row(item)
            for item in repo.list_items(
                self.db.conn, goal_id=goal_id, iteration=int(goal["iteration"])
            )
        ]
        changed = self._sync_items(goal_id, items)
        items = [
            _row(item)
            for item in repo.list_items(
                self.db.conn, goal_id=goal_id, iteration=int(goal["iteration"])
            )
        ]
        if paused:
            blocked = [
                str(item["id"])
                for item in items
                if item["status"] == GoalItemState.BLOCKED.value
            ]
            if (
                self._pause_reason(goal_id) != "blocked items require review"
                or blocked
            ):
                return self.snapshot(goal_id)
            with self.db.transaction() as conn:
                repo.update_goal(conn, goal_id, status=GoalState.ACTIVE.value)
                self._event(
                    goal_id,
                    "goal.resumed",
                    {
                        "previous_status": GoalState.PAUSED.value,
                        "reason": "blocked items recovered",
                    },
                    actor="planner",
                )
            goal = self._require_goal(goal_id)
        if any(item["status"] in _ACTIVE_ITEM_STATES for item in items):
            if changed:
                with self.db.transaction() as conn:
                    repo.update_goal(conn, goal_id, last_progress_at=utcnow_iso())
            if any(
                item["status"] in {GoalItemState.PLANNED.value, GoalItemState.QUEUED.value}
                for item in items
            ):
                return self.launch_items(goal_id)
            return self.snapshot(goal_id)
        blocked = [
            str(item["id"])
            for item in items
            if item["status"] == GoalItemState.BLOCKED.value
        ]
        if blocked:
            with self.db.transaction() as conn:
                repo.update_goal(
                    conn, goal_id, status=goal_transition(goal["status"], "pause").value
                )
                self._event(
                    goal_id,
                    "goal.paused",
                    {"reason": "blocked items require review", "item_ids": blocked},
                    actor="planner",
                )
            return self.snapshot(goal_id)
        if not items:
            return self.plan(goal_id)
        if int(goal["iteration"]) >= int(goal["max_iterations"]):
            self._complete(goal, "max_iterations reached")
            return self.snapshot(goal_id)
        continue_work, reason = self._decide_next(goal, items)
        if not continue_work:
            self._complete(goal, reason)
            return self.snapshot(goal_id)
        with self.db.transaction() as conn:
            repo.update_goal(
                conn,
                goal_id,
                iteration=int(goal["iteration"]) + 1,
                last_progress_at=utcnow_iso(),
            )
            self._event(
                goal_id,
                "goal.iteration.started",
                {"iteration": int(goal["iteration"]) + 1, "reason": reason},
            )
        return self.plan(goal_id)

    def run_pass(self, *, limit: int = 10) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for status in (GoalState.ACTIVE.value, GoalState.PAUSED.value):
            for goal in repo.list_goals(self.db.conn, status=status, limit=limit):
                goal_id = str(goal["id"])
                try:
                    results.append(self.pass_once(goal_id))
                except Exception as exc:
                    with self.db.transaction():
                        self._event(
                            goal_id,
                            "goal.pass_error",
                            {"error": f"{type(exc).__name__}: {exc}"[:1000]},
                        )
                    results.append({"goal_id": goal_id, "error": str(exc)})
        return results
