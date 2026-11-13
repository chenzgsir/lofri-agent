"""Superagent orchestration service (P1).

The service owns domain transitions and delegates all SQL to ``lofri.store``.
It reuses :class:`lofri.service.thread_service.ThreadService` to create the
Executor Session for an Assignment; the existing worker/sandbox/tool stack is
unchanged.
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
from typing import Any

from lofri.errors import ConflictError, NotFoundError
from lofri.github import GitHubError, add_issue_comment
from lofri.service.thread_service import ThreadService
from lofri.service.workspace_audit import audit_workspace
from lofri.store import repo_router
from lofri.store import repo_superagent as repo
from lofri.store.db import Database
from lofri.superagent.assessor import Assessor, KeywordAssessor
from lofri.superagent.state import (
    AssignmentState,
    ReportKind,
    TicketStage,
    TicketState,
    assignment_transition,
    report_effect,
    ticket_transition,
)
from lofri.timeutil import utcnow_iso

SOURCE_KINDS = {"github", "feishu", "manual"}
DECISIONS = {"accept", "stop", "ignore", "unavailable"}


class SuperagentService:
    def __init__(
        self,
        db: Database,
        threads: ThreadService,
        *,
        assessor: Assessor | None = None,
    ) -> None:
        self.db = db
        self.threads = threads
        self.assessor: Assessor = assessor or KeywordAssessor()

    # ---------------------------------------------------------------- sources
    def create_source(
        self, kind: str, name: str, config: dict[str, Any] | None = None
    ) -> str:
        if kind not in SOURCE_KINDS:
            raise ValueError(f"unsupported source kind: {kind}")
        with self.db.transaction() as conn:
            if repo.get_source_by_name(conn, name) is not None:
                raise ConflictError(f"source already exists: {name}")
            source_id = repo.create_source(conn, kind=kind, name=name, config=config)
            repo.add_event(
                conn,
                ticket_id=None,
                thread_id=None,
                type="source.created",
                payload={"source_id": source_id, "kind": kind, "name": name},
            )
            return source_id

    def ensure_source(self, kind: str, name: str, config: dict[str, Any] | None = None) -> str:
        existing = self.get_source_by_name(name)
        if existing is not None:
            return str(existing["id"])
        return self.create_source(kind, name, config)

    def get_source(self, source_id: str) -> dict[str, Any]:
        row = repo.get_source(self.db.conn, source_id)
        if row is None:
            raise NotFoundError(f"source not found: {source_id}")
        return _row(row)

    def get_source_by_name(self, name: str) -> dict[str, Any] | None:
        row = repo.get_source_by_name(self.db.conn, name)
        return _row(row) if row is not None else None

    def list_sources(self) -> list[dict[str, Any]]:
        return [_row(row) for row in repo.list_sources(self.db.conn)]

    def find_github_source(self, repo_full_name: str) -> dict[str, Any] | None:
        for source in self.list_sources():
            if source.get("kind") != "github":
                continue
            config = source.get("config") or {}
            if config.get("repo") == repo_full_name:
                return source
        return None

    def source_policy_detail(self, source_id: str) -> dict[str, Any]:
        policy = self.latest_policy()
        row = repo.get_source_policy(self.db.conn, source_id, int(policy["version"]))
        if row is None:
            return {"allowed": [], "bots": [], "admission": {}}
        allowed = _loads(row["allowed_json"])
        bots = _loads(row["bots_json"])
        admission = _loads(row["admission_json"])
        return {
            "allowed": allowed if isinstance(allowed, list) else [],
            "bots": bots if isinstance(bots, list) else [],
            "admission": admission if isinstance(admission, dict) else {},
        }

    def publish_policy(
        self, mode: str, rules: list[dict[str, Any]] | None = None
    ) -> int:
        if mode not in {"off", "observe", "auto"}:
            raise ValueError(f"unsupported policy mode: {mode}")
        old = repo.latest_policy(self.db.conn)
        with self.db.transaction() as conn:
            version = repo.create_policy(conn, mode=mode, rules=rules)
            if old is not None:
                for source in repo.list_sources(conn):
                    row = repo.get_source_policy(
                        conn, str(source["id"]), int(old["version"])
                    )
                    if row is None:
                        continue
                    repo.set_source_policy(
                        conn,
                        source_id=str(source["id"]),
                        policy_version=version,
                        allowed=_loads(row["allowed_json"]),
                        bots=_loads(row["bots_json"]),
                        admission=_loads(row["admission_json"]),
                    )
            repo.add_event(
                conn,
                ticket_id=None,
                thread_id=None,
                type="policy.published",
                payload={"version": version, "mode": mode},
            )
            return version

    def source_allowed(self, source_id: str) -> list[str]:
        policy = self.latest_policy()
        row = repo.get_source_policy(self.db.conn, source_id, int(policy["version"]))
        if row is None:
            return []
        parsed = _loads(row["allowed_json"])
        return [str(item) for item in parsed] if isinstance(parsed, list) else []

    # ---------------------------------------------------------------- policies
    def create_policy(
        self, mode: str = "observe", rules: list[dict[str, Any]] | None = None
    ) -> int:
        if mode not in {"off", "observe", "auto"}:
            raise ValueError(f"unsupported policy mode: {mode}")
        with self.db.transaction() as conn:
            version = repo.create_policy(conn, mode=mode, rules=rules)
            repo.add_event(
                conn,
                ticket_id=None,
                thread_id=None,
                type="policy.created",
                payload={"version": version, "mode": mode},
            )
            return version

    def latest_policy(self) -> dict[str, Any]:
        row = repo.latest_policy(self.db.conn)
        if row is None:
            self.create_policy()
            row = repo.latest_policy(self.db.conn)
        assert row is not None
        return _row(row)

    def set_source_policy(
        self,
        source_id: str,
        policy_version: int,
        *,
        allowed: list[str] | None = None,
        bots: list[str] | None = None,
        admission: dict[str, Any] | None = None,
    ) -> None:
        with self.db.transaction() as conn:
            repo.set_source_policy(
                conn,
                source_id=source_id,
                policy_version=policy_version,
                allowed=allowed,
                bots=bots,
                admission=admission,
            )

    # ------------------------------------------------------------------ threads
    def create_thread(self, source_id: str, external_key: str, title: str) -> str:
        with self.db.transaction() as conn:
            if repo.get_source(conn, source_id) is None:
                raise NotFoundError(f"source not found: {source_id}")
            existing = repo.get_thread_by_external(conn, source_id, external_key)
            if existing is not None:
                return str(existing["id"])
            thread_id = repo.create_thread(
                conn,
                source_id=source_id,
                external_key=external_key,
                title=title,
            )
            repo.add_event(
                conn,
                ticket_id=None,
                thread_id=thread_id,
                type="thread.created",
                payload={"external_key": external_key, "title": title},
            )
            return thread_id

    def get_thread(self, thread_id: str) -> dict[str, Any]:
        row = repo.get_thread(self.db.conn, thread_id)
        if row is None:
            raise NotFoundError(f"thread not found: {thread_id}")
        return _row(row)

    def get_trigger(self, trigger_id: str) -> dict[str, Any]:
        row = repo.get_trigger(self.db.conn, trigger_id)
        if row is None:
            raise NotFoundError(f"trigger not found: {trigger_id}")
        return _row(row)

    def list_threads(self, limit: int = 100) -> list[dict[str, Any]]:
        return [_row(row) for row in repo.list_threads(self.db.conn, limit=limit)]

    def list_triggers(self, thread_id: str) -> list[dict[str, Any]]:
        return [_row(row) for row in repo.list_triggers(self.db.conn, thread_id)]

    def list_evals(self, limit: int = 100) -> list[dict[str, Any]]:
        return [
            _row(row) for row in repo.list_all_evals(self.db.conn, limit=limit)
        ]

    def list_attentions(self, status: str | None = "open") -> list[dict[str, Any]]:
        return [
            _row(row)
            for row in repo.list_all_attentions(self.db.conn, status=status)
        ]

    def thread_detail(self, thread_id: str) -> dict[str, Any]:
        thread = self.get_thread(thread_id)
        return {
            "thread": thread,
            "triggers": self.list_triggers(thread_id),
            "evals": [
                _row(row)
                for row in repo.list_evals(self.db.conn, thread_id)
            ],
            "ticket": self.ticket_for_thread(thread_id),
        }

    # ----------------------------------------------------------------- triggers
    def ingest_trigger(
        self,
        thread_id: str,
        *,
        external_id: str,
        kind: str,
        actor: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            thread = repo.get_thread(conn, thread_id)
            if thread is None:
                raise NotFoundError(f"thread not found: {thread_id}")
            source_id = str(thread["source_id"])
            existing = repo.get_trigger_by_external(conn, source_id, external_id)
            if existing is not None:
                return {"trigger_id": str(existing["id"]), "created": False}
            trigger_id = repo.create_trigger(
                conn,
                source_id=source_id,
                thread_id=thread_id,
                external_id=external_id,
                kind=kind,
                actor=actor,
                payload=payload,
            )
            if trigger_id is None:  # pragma: no cover - unique guard raced
                existing = repo.get_trigger_by_external(conn, source_id, external_id)
                assert existing is not None
                return {"trigger_id": str(existing["id"]), "created": False}
            repo.touch_thread(conn, thread_id)
            repo.add_event(
                conn,
                ticket_id=None,
                thread_id=thread_id,
                type="trigger.ingested",
                actor=actor or "system",
                payload={"trigger_id": trigger_id, "kind": kind},
            )
            return {"trigger_id": trigger_id, "created": True}

    # -------------------------------------------------------------------- evals
    def _source_policy(
        self, conn: Any, source_id: str, policy_version: int
    ) -> tuple[list[str], list[str], dict[str, Any]]:
        row = repo.get_source_policy(conn, source_id, policy_version)
        if row is None:
            return [], [], {}
        allowed = _loads(row["allowed_json"])
        bots = _loads(row["bots_json"])
        admission = _loads(row["admission_json"])
        return (
            [str(item) for item in allowed] if isinstance(allowed, list) else [],
            [str(item) for item in bots] if isinstance(bots, list) else [],
            admission if isinstance(admission, dict) else {},
        )

    def _gate(
        self,
        conn: Any,
        trigger: Any,
        thread: Any,
        policy: Any,
    ) -> tuple[str | None, str]:
        allowed, bots, admission = self._source_policy(
            conn, str(thread["source_id"]), int(policy["version"])
        )
        actor = str(trigger["actor"] or "")
        addressed = bool(_loads(trigger["payload_json"]).get("addressed", True))
        if actor in allowed and addressed:
            return "explicit", f"allowlisted actor {actor}"
        if actor in bots and (addressed or admission.get("bots_receive_all")):
            return "inferred", f"bot candidate {actor}"
        if admission.get("unlisted") == "inferred":
            return "inferred", f"unlisted candidate {actor}"
        return None, f"not admitted: {actor or '<unknown>'}"

    def _assess(self, policy: Any, trigger: Any) -> list[str]:
        rules = _loads(policy["rules_json"])
        if not isinstance(rules, list):
            return []
        payload = _loads(trigger["payload_json"])
        text = f"{payload.get('title') or ''}\n{payload.get('body') or ''}".strip()
        valid_rules = [rule for rule in rules if isinstance(rule, dict)]
        return self.assessor.assess(valid_rules, text)

    def evaluate_with_policy(self, trigger_id: str) -> dict[str, Any]:
        """Deterministic gate + rule assessment + accept mode."""
        with self.db.transaction() as conn:
            trigger = repo.get_trigger(conn, trigger_id)
            if trigger is None:
                raise NotFoundError(f"trigger not found: {trigger_id}")
            thread = repo.get_thread(conn, str(trigger["thread_id"]))
            assert thread is not None
            existing_ticket = repo.get_ticket_by_origin_trigger(conn, trigger_id)
            if existing_ticket is not None:
                return {
                    "decision": "accept",
                    "strength": "explicit",
                    "ticket_id": str(existing_ticket["id"]),
                    "matched_rules": [],
                    "reason": "already accepted",
                }
            policy = repo.latest_policy(conn)
            if policy is None:
                version = repo.create_policy(conn, mode="observe", rules=[])
                policy = repo.get_policy(conn, version)
            assert policy is not None
            strength, reason = self._gate(conn, trigger, thread, policy)
            decision = "ignore"
            matched_rules: list[str] = []
            if strength == "explicit":
                decision = "accept"
            elif strength == "inferred":
                mode = str(policy["mode"])
                matched_rules = self._assess(policy, trigger)
                if not matched_rules:
                    reason = "assessment: no rule matched"
                elif mode == "off":
                    reason = "accept mode off"
                elif mode == "observe":
                    reason = "would accept (observe mode)"
                elif mode == "auto":
                    decision = "accept"
                else:
                    reason = f"unknown accept mode: {mode}"
            eval_id = repo.create_eval(
                conn,
                thread_id=str(thread["id"]),
                policy_version=int(policy["version"]),
                decision=decision,
                strength=strength,
                reason=reason,
                matched_rules=matched_rules,
            )
            repo.create_decision(
                conn,
                trigger_id=trigger_id,
                eval_id=eval_id,
                decision=decision,
                strength=strength,
                reason=reason,
            )
            ticket_id: str | None = None
            if decision == "accept" and strength is not None:
                mandate_id = repo.create_mandate(
                    conn,
                    policy_version=int(policy["version"]),
                    scope={
                        "thread_id": str(thread["id"]),
                        "source_id": str(thread["source_id"]),
                    },
                    strength=strength,
                    rules=matched_rules,
                    sender={"actor": trigger["actor"]},
                )
                payload = _loads(trigger["payload_json"])
                title = str(payload.get("title") or thread["title"])
                ticket_id = repo.create_ticket(
                    conn,
                    source_id=str(thread["source_id"]),
                    mandate_id=mandate_id,
                    origin_trigger_id=trigger_id,
                    origin_eval_id=eval_id,
                    title=title,
                    stage=TicketStage.WORKING_QUEUED.value,
                )
                repo.create_subscription(
                    conn, ticket_id=ticket_id, thread_id=str(thread["id"])
                )
                repo.add_event(
                    conn,
                    ticket_id=ticket_id,
                    thread_id=str(thread["id"]),
                    type="ticket.created",
                    actor=strength,
                    payload={
                        "mandate_id": mandate_id,
                        "eval_id": eval_id,
                        "trigger_id": trigger_id,
                        "matched_rules": matched_rules,
                    },
                )
            repo.add_event(
                conn,
                ticket_id=ticket_id,
                thread_id=str(thread["id"]),
                type="eval.decided",
                payload={
                    "eval_id": eval_id,
                    "decision": decision,
                    "strength": strength,
                    "reason": reason,
                    "matched_rules": matched_rules,
                },
            )
            return {
                "eval_id": eval_id,
                "decision": decision,
                "strength": strength,
                "ticket_id": ticket_id,
                "matched_rules": matched_rules,
                "reason": reason,
            }

    def evaluate(
        self,
        trigger_id: str,
        *,
        decision: str = "accept",
        strength: str = "explicit",
        reason: str = "",
        matched_rules: list[str] | None = None,
        policy_version: int | None = None,
    ) -> dict[str, Any]:
        if decision not in DECISIONS:
            raise ValueError(f"unsupported decision: {decision}")
        if strength not in {"explicit", "inferred"}:
            raise ValueError(f"unsupported strength: {strength}")
        with self.db.transaction() as conn:
            trigger = repo.get_trigger(conn, trigger_id)
            if trigger is None:
                raise NotFoundError(f"trigger not found: {trigger_id}")
            thread = repo.get_thread(conn, str(trigger["thread_id"]))
            assert thread is not None
            if decision == "accept":
                accepted = repo.get_decision_for_trigger(conn, trigger_id)
                existing_ticket = repo.get_ticket_by_origin_trigger(conn, trigger_id)
                if existing_ticket is not None and accepted is not None:
                    return {
                        "eval_id": str(accepted["eval_id"]),
                        "decision_id": str(accepted["id"]),
                        "decision": "accept",
                        "ticket_id": str(existing_ticket["id"]),
                    }
            policy = (
                repo.get_policy(conn, policy_version)
                if policy_version is not None
                else repo.latest_policy(conn)
            )
            if policy is None:
                version = repo.create_policy(conn, mode="observe", rules=[])
                policy = repo.get_policy(conn, version)
            assert policy is not None
            eval_id = repo.create_eval(
                conn,
                thread_id=str(thread["id"]),
                policy_version=int(policy["version"]),
                decision=decision,
                strength=strength,
                reason=reason,
                matched_rules=matched_rules,
            )
            decision_id = repo.create_decision(
                conn,
                trigger_id=trigger_id,
                eval_id=eval_id,
                decision=decision,
                strength=strength,
                reason=reason,
            )
            ticket_id: str | None = None
            if decision == "accept":
                mandate_id = repo.create_mandate(
                    conn,
                    policy_version=int(policy["version"]),
                    scope={"thread_id": str(thread["id"]), "source_id": str(thread["source_id"])},
                    strength=strength,
                    rules=matched_rules or [],
                    sender={"actor": trigger["actor"]},
                )
                payload = _loads(trigger["payload_json"])
                title = str(payload.get("title") or thread["title"])
                ticket_id = repo.create_ticket(
                    conn,
                    source_id=str(thread["source_id"]),
                    mandate_id=mandate_id,
                    origin_trigger_id=trigger_id,
                    origin_eval_id=eval_id,
                    title=title,
                    stage=TicketStage.WORKING_QUEUED.value,
                )
                repo.create_subscription(
                    conn, ticket_id=ticket_id, thread_id=str(thread["id"])
                )
                repo.add_event(
                    conn,
                    ticket_id=ticket_id,
                    thread_id=str(thread["id"]),
                    type="ticket.created",
                    actor=strength,
                    payload={
                        "mandate_id": mandate_id,
                        "eval_id": eval_id,
                        "trigger_id": trigger_id,
                    },
                )
            repo.add_event(
                conn,
                ticket_id=ticket_id,
                thread_id=str(thread["id"]),
                type="eval.decided",
                payload={"eval_id": eval_id, "decision": decision, "reason": reason},
            )
            return {
                "eval_id": eval_id,
                "decision_id": decision_id,
                "decision": decision,
                "ticket_id": ticket_id,
            }

    # ------------------------------------------------------------------ tickets
    def get_ticket(self, ticket_id: str) -> dict[str, Any]:
        row = repo.get_ticket(self.db.conn, ticket_id)
        if row is None:
            raise NotFoundError(f"ticket not found: {ticket_id}")
        return _row(row)

    def list_tickets(
        self, *, state: str | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        return [
            _row(row)
            for row in repo.list_tickets(self.db.conn, state=state, limit=limit)
        ]

    def ticket_for_thread(self, thread_id: str) -> dict[str, Any] | None:
        row = repo.get_ticket_for_thread(self.db.conn, thread_id)
        return _row(row) if row is not None else None

    def assign_ticket(
        self,
        ticket_id: str,
        *,
        project_name: str,
        actor: str = "system",
        goal_note: str | None = None,
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            ticket = repo.get_ticket(conn, ticket_id)
            if ticket is None:
                raise NotFoundError(f"ticket not found: {ticket_id}")
            if ticket["state"] != TicketState.OPEN.value:
                raise ConflictError(f"ticket is {ticket['state']}, expected open")
            if repo.running_assignment(conn, ticket_id) is not None:
                raise ConflictError(f"ticket already has an active assignment: {ticket_id}")
            assignment_id = repo.create_assignment(conn, ticket_id=ticket_id)
            repo.add_event(
                conn,
                ticket_id=ticket_id,
                thread_id=None,
                type="assignment.created",
                actor=actor,
                payload={"assignment_id": assignment_id},
            )
        # Create the Executor Session outside the assignment transaction; the
        # ThreadService owns its own transaction and event log.
        details = ""
        acceptance = ""
        origin_trigger_id = ticket["origin_trigger_id"]
        if origin_trigger_id:
            origin = repo.get_trigger(self.db.conn, str(origin_trigger_id))
            if origin is not None:
                payload = _loads(origin["payload_json"])
                details = str(payload.get("body") or "")
                acceptance = str(
                    payload.get("acceptance")
                    or payload.get("acceptance_criteria")
                    or ""
                )
        acceptance_text = (
            acceptance
            or "Implement the requirement, verify the result, and finish with a summary."
        )
        goal = (
            f"Work on Superagent ticket {ticket_id}: {ticket['title']}.\n\n"
            "Requirement:\n"
            f"{details or 'No description; infer the work from the title.'}\n\n"
            "Acceptance criteria:\n"
            f"{acceptance_text}"
        )
        if goal_note:
            goal += f"\n\n{goal_note}"
        try:
            executor_thread_id = self.threads.create_thread(
                project_name=project_name,
                title=f"[ticket] {ticket['title']}",
                goal=goal,
            )
        except Exception:
            with self.db.transaction() as conn:
                repo.update_assignment(
                    conn,
                    assignment_id,
                    state=AssignmentState.ENDED.value,
                    ended_at=utcnow_iso(),
                )
            raise
        with self.db.transaction() as conn:
            assignment_state = assignment_transition(
                AssignmentState.PENDING, "launch"
            ).value
            repo.update_assignment(
                conn,
                assignment_id,
                state=assignment_state,
                executor_thread_id=executor_thread_id,
                started_at=utcnow_iso(),
            )
            repo.update_ticket(
                conn,
                ticket_id,
                state=TicketState.OPEN.value,
                stage=TicketStage.WORKING.value,
                outcome=None,
                ended_at=None,
            )
            repo.add_event(
                conn,
                ticket_id=ticket_id,
                thread_id=None,
                type="assignment.launched",
                actor=actor,
                payload={
                    "assignment_id": assignment_id,
                    "executor_thread_id": executor_thread_id,
                },
            )
            repo_router.enqueue_effect(
                conn,
                kind="launch",
                key=f"assignment:{assignment_id}",
                payload={
                    "assignment_id": assignment_id,
                    "ticket_id": ticket_id,
                    "executor_thread_id": executor_thread_id,
                },
            )
            for item in repo_router.list_inputs(conn, ticket_id):
                if item["delivered_at"]:
                    continue
                repo_router.enqueue_effect(
                    conn,
                    kind="delivery",
                    key=f"input:{item['id']}",
                    payload={
                        "ticket_id": ticket_id,
                        "trigger_id": item["trigger_id"] or "",
                        "input_id": str(item["id"]),
                    },
                )
        return {
            "assignment_id": assignment_id,
            "executor_thread_id": executor_thread_id,
            "state": assignment_state,
        }

    def report(
        self,
        assignment_id: str,
        *,
        kind: str,
        summary: str = "",
        payload: dict[str, Any] | None = None,
        question: str | None = None,
    ) -> dict[str, Any]:
        report = ReportKind(kind)
        with self.db.transaction() as conn:
            assignment = repo.get_assignment(conn, assignment_id)
            if assignment is None:
                raise NotFoundError(f"assignment not found: {assignment_id}")
            if assignment["state"] == AssignmentState.ENDED.value:
                raise ConflictError(f"assignment already ended: {assignment_id}")
            if assignment["state"] != AssignmentState.RUNNING.value:
                raise ConflictError(
                    f"assignment is {assignment['state']}, expected running"
                )
            ticket = repo.get_ticket(conn, str(assignment["ticket_id"]))
            assert ticket is not None
            if ticket["state"] != TicketState.OPEN.value:
                raise ConflictError(f"ticket is {ticket['state']}, expected open")
            report_id = repo.create_report(
                conn,
                assignment_id=assignment_id,
                kind=report.value,
                summary=summary,
                payload=payload,
            )
            stage, outcome, ends = report_effect(report)
            attention_id: str | None = None
            if report is ReportKind.BLOCKED and question:
                attention_id = repo.create_attention(
                    conn, ticket_id=str(ticket["id"]), question=question
                )
                stage = TicketStage.PERSON_ANSWER
            if ends:
                repo.update_assignment(
                    conn,
                    assignment_id,
                    state=assignment_transition(assignment["state"], "end").value,
                    ended_at=utcnow_iso(),
                )
            ticket_state = TicketState.OPEN.value
            ended_at: str | None = None
            if outcome is not None:
                trigger = "complete" if outcome == "completed" else "drop"
                ticket_state = ticket_transition(TicketState.OPEN, trigger).value
                ended_at = utcnow_iso()
            repo.update_ticket(
                conn,
                str(ticket["id"]),
                state=ticket_state,
                stage=stage.value,
                outcome=outcome,
                ended_at=ended_at,
            )
            repo.add_event(
                conn,
                ticket_id=str(ticket["id"]),
                thread_id=None,
                type="report.created",
                payload={
                    "report_id": report_id,
                    "assignment_id": assignment_id,
                    "kind": report.value,
                    "stage": stage.value,
                    "outcome": outcome,
                    "attention_id": attention_id,
                },
            )
            repo_router.enqueue_effect(
                conn,
                kind="relay",
                key=f"report:{report_id}",
                payload={
                    "report_id": report_id,
                    "ticket_id": str(ticket["id"]),
                    "kind": report.value,
                    "summary": summary,
                    "stage": stage.value,
                },
            )
            return {
                "report_id": report_id,
                "kind": report.value,
                "ticket_id": str(ticket["id"]),
                "ticket_state": ticket_state,
                "stage": stage.value,
                "outcome": outcome,
                "attention_id": attention_id,
            }

    def resume_ticket(self, ticket_id: str, *, actor: str = "person") -> dict[str, Any]:
        with self.db.transaction() as conn:
            ticket = repo.get_ticket(conn, ticket_id)
            if ticket is None:
                raise NotFoundError(f"ticket not found: {ticket_id}")
            if ticket["state"] != TicketState.ENDED.value:
                raise ConflictError(f"ticket is {ticket['state']}, expected ended")
            if not self._mandate_valid(conn, ticket):
                raise ConflictError("mandate no longer valid under current policy")
            new_state = ticket_transition(TicketState.ENDED, "resume").value
            repo.update_ticket(
                conn,
                ticket_id,
                state=new_state,
                stage=TicketStage.WORKING_QUEUED.value,
                outcome=None,
                ended_at=None,
            )
            repo.add_event(
                conn,
                ticket_id=ticket_id,
                thread_id=None,
                type="ticket.resumed",
                actor=actor,
                payload={"previous_outcome": ticket["outcome"]},
            )
            return _row(repo.get_ticket(conn, ticket_id))

    def stop_ticket(self, ticket_id: str, *, actor: str = "person") -> dict[str, Any]:
        with self.db.transaction() as conn:
            ticket = repo.get_ticket(conn, ticket_id)
            if ticket is None:
                raise NotFoundError(f"ticket not found: {ticket_id}")
            if ticket["state"] != TicketState.OPEN.value:
                raise ConflictError(f"ticket is {ticket['state']}, expected open")
            active = repo.running_assignment(conn, ticket_id)
            if active is not None:
                trigger = "cancel" if active["state"] == "pending" else "end"
                repo.update_assignment(
                    conn,
                    str(active["id"]),
                    state=assignment_transition(active["state"], trigger).value,
                    ended_at=utcnow_iso(),
                )
            repo.update_ticket(
                conn,
                ticket_id,
                state=ticket_transition(TicketState.OPEN, "stop").value,
                stage=TicketStage.ENDED.value,
                outcome="stopped",
                ended_at=utcnow_iso(),
            )
            repo.add_event(
                conn,
                ticket_id=ticket_id,
                thread_id=None,
                type="ticket.stopped",
                actor=actor,
                payload={},
            )
            return _row(repo.get_ticket(conn, ticket_id))

    def _ticket_project(self, ticket_id: str) -> str:
        detail = self.ticket_detail(ticket_id)
        for assignment in reversed(detail["assignments"]):
            thread_id = assignment.get("executor_thread_id")
            if not thread_id:
                continue
            thread = self.threads.get_thread(str(thread_id))
            if thread is not None:
                return str(thread["project_name"])
        return ""

    def get_assignment(self, assignment_id: str) -> dict[str, Any]:
        row = repo.get_assignment(self.db.conn, assignment_id)
        if row is None:
            raise NotFoundError(f"assignment not found: {assignment_id}")
        return _row(row)

    def report_executor(
        self, executor_thread_id: str, status: str, summary: str = ""
    ) -> dict[str, Any] | None:
        assignment = repo.get_assignment_by_executor_thread(
            self.db.conn, executor_thread_id
        )
        if assignment is None:
            return None
        kind = "ready" if status == "COMPLETED" else "failed"
        payload: dict[str, Any] = {}
        question: str | None = None
        if status == "SUSPENDED":
            kind = "blocked"
            question = (
                "Executor reached its step budget and was suspended; "
                "review the artifacts and resume or retry."
            )
        if status == "COMPLETED":
            thread = self.threads.get_thread(executor_thread_id)
            if thread is not None:
                goal = ""
                with contextlib.suppress(TypeError, ValueError):
                    input_value = json.loads(str(thread["input_json"] or "{}"))
                    if isinstance(input_value, dict):
                        goal = str(input_value.get("goal") or "")
                audit = audit_workspace(
                    goal,
                    Path(str(thread["workspace_dir"])),
                    [
                        str(row["rel_path"] or row["name"])
                        for row in self.threads.list_artifacts(executor_thread_id)
                    ],
                )
                payload = {"workspace_audit": audit}
                raw_unexpected = audit.get("unexpected") or []
                unexpected = (
                    [str(item) for item in raw_unexpected]
                    if isinstance(raw_unexpected, list)
                    else []
                )
                if audit.get("available") and unexpected:
                    kind = "blocked"
                    question = (
                        "Executor completed, but the workspace contains files "
                        "outside the goal scope: "
                        + ", ".join(str(item) for item in unexpected)
                        + ". Review/clean them and retry."
                    )
                    summary = (
                        f"{summary or 'executor completed'}; "
                        f"unexpected files: {', '.join(str(item) for item in unexpected)}"
                    )
        return self.report(
            str(assignment["id"]),
            kind=kind,
            summary=summary or f"executor {status.lower()}",
            payload=payload or None,
            question=question,
        )

    def retry_ticket(
        self,
        ticket_id: str,
        *,
        project_name: str | None = None,
        actor: str = "person",
    ) -> dict[str, Any]:
        ticket = self.get_ticket(ticket_id)
        if ticket["state"] != TicketState.OPEN.value:
            raise ConflictError(f"ticket is {ticket['state']}, expected open")
        if ticket["stage"] not in {
            TicketStage.PERSON_BLOCKED.value,
            TicketStage.PERSON_FAILED.value,
            TicketStage.PERSON_ANSWER.value,
            TicketStage.WORKING_QUEUED.value,
            TicketStage.IDLE.value,
        }:
            raise ConflictError(f"ticket is not retryable in stage {ticket['stage']}")
        project = project_name or self._ticket_project(ticket_id)
        if not project:
            raise ConflictError("ticket has no executor project to retry")
        return self.assign_ticket(ticket_id, project_name=project, actor=actor)

    def restart_assignment(
        self,
        assignment_id: str,
        *,
        project_name: str | None = None,
        recovery_note: str = "Host restarted; verify the workspace before repeating work.",
        actor: str = "recovery",
    ) -> dict[str, Any]:
        assignment = repo.get_assignment(self.db.conn, assignment_id)
        if assignment is None:
            raise NotFoundError(f"assignment not found: {assignment_id}")
        ticket_id = str(assignment["ticket_id"])
        ticket = self.get_ticket(ticket_id)
        if ticket["state"] != TicketState.OPEN.value:
            raise ConflictError(f"ticket is {ticket['state']}, expected open")
        project = project_name or self._ticket_project(ticket_id)
        if not project:
            raise ConflictError("assignment has no executor project")
        with self.db.transaction() as conn:
            current = repo.get_assignment(conn, assignment_id)
            assert current is not None
            if current["state"] != AssignmentState.ENDED.value:
                trigger = "cancel" if current["state"] == "pending" else "end"
                repo.update_assignment(
                    conn,
                    assignment_id,
                    state=assignment_transition(current["state"], trigger).value,
                    ended_at=utcnow_iso(),
                )
            repo.add_event(
                conn,
                ticket_id=ticket_id,
                thread_id=None,
                type="assignment.restarted",
                actor=actor,
                payload={"assignment_id": assignment_id},
            )
        return self.assign_ticket(
            ticket_id,
            project_name=project,
            actor=actor,
            goal_note=recovery_note,
        )

    def recover_assignments(self) -> list[str]:
        """Fail active Assignments after a host restart, keeping Tickets retryable."""
        recovered: list[str] = []
        for assignment in repo.list_all_assignments(self.db.conn, state="running"):
            assignment_id = str(assignment["id"])
            ticket_id = str(assignment["ticket_id"])
            try:
                self.report(
                    assignment_id,
                    kind="failed",
                    summary="host restarted",
                    payload={"recovered": True},
                )
            except ConflictError:
                continue
            recovered.append(assignment_id)
            with self.db.transaction() as conn:
                repo.add_event(
                    conn,
                    ticket_id=ticket_id,
                    thread_id=None,
                    type="assignment.recovered",
                    actor="recovery",
                    payload={"assignment_id": assignment_id},
                )
        return recovered

    def note_ticket(
        self, ticket_id: str, note: str, *, actor: str = "router"
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            ticket = repo.get_ticket(conn, ticket_id)
            if ticket is None:
                raise NotFoundError(f"ticket not found: {ticket_id}")
            repo.add_event(
                conn,
                ticket_id=ticket_id,
                thread_id=None,
                type="ticket.note",
                actor=actor,
                payload={"note": note},
            )
            return _row(repo.get_ticket(conn, ticket_id))

    def reply_ticket(
        self, ticket_id: str, body: str, *, actor: str = "router"
    ) -> dict[str, Any]:
        """Post a reply through the ticket's Source channel (dry-run by default)."""
        with self.db.transaction() as conn:
            ticket = repo.get_ticket(conn, ticket_id)
            if ticket is None:
                raise NotFoundError(f"ticket not found: {ticket_id}")
            origin = (
                repo.get_trigger(conn, str(ticket["origin_trigger_id"]))
                if ticket["origin_trigger_id"]
                else None
            )
            if origin is None:
                raise ValueError("ticket has no origin trigger")
            payload = _loads(origin["payload_json"])
            repo_name = str(payload.get("repo") or "")
            number = payload.get("number")
            if not repo_name or not isinstance(number, int):
                raise ValueError("origin trigger has no GitHub repo/number")
            source = repo.get_source(conn, str(ticket["source_id"]))
            config = _loads(source["config_json"]) if source is not None else {}
        dry_run = bool(config.get("channel_dry_run", True))
        try:
            result = add_issue_comment(
                repo=repo_name, issue_number=number, body=body, dry_run=dry_run
            )
        except GitHubError as exc:
            with self.db.transaction() as conn:
                repo.create_outbound_message(
                    conn,
                    ticket_id=ticket_id,
                    payload={"body": body, "kind": "router_reply", "error": str(exc)},
                    status="failed",
                )
                repo.add_event(
                    conn,
                    ticket_id=ticket_id,
                    thread_id=None,
                    type="reply.failed",
                    actor=actor,
                    payload={"error": str(exc)},
                )
            raise
        with self.db.transaction() as conn:
            outbound_id = repo.create_outbound_message(
                conn,
                ticket_id=ticket_id,
                payload={
                    "body": body,
                    "kind": "router_reply",
                    "repo": repo_name,
                    "number": number,
                    "result": result,
                },
                status="dry_run" if dry_run else "sent",
            )
            repo.add_event(
                conn,
                ticket_id=ticket_id,
                thread_id=None,
                type="reply.sent",
                actor=actor,
                payload={"outbound_id": outbound_id, "dry_run": dry_run},
            )
            return _row(repo.get_outbound_message(conn, outbound_id))

    def list_outbound(
        self, ticket_id: str | None = None, *, limit: int = 100
    ) -> list[dict[str, Any]]:
        return [
            _row(row)
            for row in repo.list_outbound_messages(
                self.db.conn, ticket_id=ticket_id, limit=limit
            )
        ]

    def create_attention(self, ticket_id: str, question: str) -> dict[str, Any]:
        with self.db.transaction() as conn:
            attention_id = repo.create_attention(
                conn, ticket_id=ticket_id, question=question
            )
            repo.update_ticket(
                conn,
                ticket_id,
                state=TicketState.OPEN.value,
                stage=TicketStage.PERSON_ANSWER.value,
                outcome=None,
                ended_at=None,
            )
            repo.add_event(
                conn,
                ticket_id=ticket_id,
                thread_id=None,
                type="attention.created",
                payload={"attention_id": attention_id, "question": question},
            )
            return _row(repo.get_attention(conn, attention_id))

    def answer_attention(
        self, attention_id: str, *, answer: str, actor: str = "person"
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            attention = repo.get_attention(conn, attention_id)
            if attention is None:
                raise NotFoundError(f"attention not found: {attention_id}")
            if not repo.answer_attention(conn, attention_id, answered_by=actor):
                raise ConflictError(f"attention already answered: {attention_id}")
            ticket_id = str(attention["ticket_id"])
            ticket = repo.get_ticket(conn, ticket_id)
            if ticket is not None and ticket["stage"] == TicketStage.PERSON_ANSWER.value:
                repo.update_ticket(
                    conn,
                    ticket_id,
                    state=TicketState.OPEN.value,
                    stage=TicketStage.WORKING_QUEUED.value,
                    outcome=None,
                    ended_at=None,
                )
            repo.add_event(
                conn,
                ticket_id=ticket_id,
                thread_id=None,
                type="attention.answered",
                actor=actor,
                payload={"attention_id": attention_id, "answer": answer},
            )
            return _row(repo.get_attention(conn, attention_id))

    def _mandate_valid(self, conn: Any, ticket: Any) -> bool:
        mandate = repo.get_mandate(conn, str(ticket["mandate_id"]))
        if mandate is None:
            return False
        if mandate["strength"] == "explicit":
            return True
        policy = repo.latest_policy(conn)
        if policy is None or policy["mode"] != "auto":
            return False
        current_rules = _loads(policy["rules_json"])
        current_ids: set[str] = set()
        if isinstance(current_rules, list):
            current_ids = {
                str(rule.get("id") or rule.get("name"))
                for rule in current_rules
                if isinstance(rule, dict)
            }
        required = _loads(mandate["rules_json"])
        if not isinstance(required, list):
            return False
        return all(str(rule) in current_ids for rule in required)

    def ticket_detail(self, ticket_id: str) -> dict[str, Any]:
        ticket = repo.get_ticket(self.db.conn, ticket_id)
        if ticket is None:
            raise NotFoundError(f"ticket not found: {ticket_id}")
        mandate = repo.get_mandate(self.db.conn, str(ticket["mandate_id"]))
        assignments = repo.list_assignments(self.db.conn, ticket_id)
        reports: list[dict[str, Any]] = []
        for assignment in assignments:
            reports.extend(
                _row(row) for row in repo.list_reports(self.db.conn, str(assignment["id"]))
            )
        return {
            "ticket": _row(ticket),
            "mandate": _row(mandate) if mandate is not None else None,
            "subscriptions": [
                _row(row) for row in repo.list_subscriptions(self.db.conn, ticket_id)
            ],
            "assignments": [_row(row) for row in assignments],
            "reports": reports,
            "attentions": [
                _row(row)
                for row in repo.list_attentions(
                    self.db.conn, ticket_id, status=None
                )
            ],
            "events": [_row(row) for row in repo.list_events(self.db.conn, ticket_id=ticket_id)],
        }


def _row(row: Any) -> dict[str, Any]:
    value = dict(row)
    json_fields = (
        "config_json",
        "payload_json",
        "rules_json",
        "scope_json",
        "sender_json",
        "admission_json",
        "allowed_json",
        "bots_json",
        "matched_rules_json",
        "result_json",
    )
    for key in json_fields:
        if key in value and isinstance(value[key], str):
            target = key.removesuffix("_json") if key.endswith("_json") else key
            with contextlib.suppress(json.JSONDecodeError):
                value[target] = json.loads(value[key])
    return value


def _loads(value: str | None) -> Any:
    if not value:
        return {}
    return json.loads(value)
