"""Router / Main Session engine (P7.1).

This is the first control-plane split: a persistent main session, a queued
candidate stream, durable route decisions, effects and ticket inputs. The
existing SuperagentService remains the Ticket/Eval facade for now; the Router
calls it for accept/ignore and records every routing decision.

Later phases move Ticket creation and assignment launch behind this engine and
drive it from a real Main Session loop.
"""

from __future__ import annotations

import contextlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from lofri.errors import ConflictError, NotFoundError
from lofri.store import repo_router as repo
from lofri.store import repo_superagent as sa_repo
from lofri.store.db import Database
from lofri.superagent.service import SuperagentService
from lofri.timeutil import utcnow_iso

CANDIDATE_STATES = {"queued", "delivered", "decided", "expired"}
ROUTE_KINDS = {"accept", "attach", "stop", "ignore"}


class RouterEngine:
    def __init__(self, db: Database, service: SuperagentService) -> None:
        self.db = db
        self.service = service

    # --------------------------------------------------------------- main session
    def ensure_main_session(self) -> dict[str, Any]:
        with self.db.transaction() as conn:
            row = repo.latest_main_session(conn)
            if row is None:
                session_id = repo.create_main_session(conn)
                repo.append_main_message(
                    conn,
                    session_id=session_id,
                    role="system",
                    content="Router main session started",
                )
                row = repo.get_main_session(conn, session_id)
            assert row is not None
            return _row(row)

    def main_session(self) -> dict[str, Any]:
        session = self.ensure_main_session()
        messages = [
            _row(row)
            for row in repo.list_main_messages(self.db.conn, str(session["id"]))
        ]
        return {"session": session, "messages": messages}

    # ------------------------------------------------------------------ candidates
    def enqueue_candidate(
        self,
        trigger_id: str,
        *,
        strength: str | None = None,
        basis: dict[str, Any] | None = None,
        policy_version: int | None = None,
        eval_id: str | None = None,
        priority: int = 0,
        now: str | None = None,
    ) -> dict[str, Any]:
        session = self.ensure_main_session()
        with self.db.transaction() as conn:
            trigger = self.service.get_trigger(trigger_id)
            thread = self.service.get_thread(str(trigger["thread_id"]))
            candidate_id = repo.create_candidate(
                conn,
                session_id=str(session["id"]),
                trigger_id=trigger_id,
                thread_id=str(thread["id"]),
                eval_id=eval_id,
                strength=strength,
                basis=basis,
                policy_version=policy_version,
                priority=priority,
                now=now,
            )
            if candidate_id is None:
                existing = _candidate_by_trigger(conn, trigger_id)
                assert existing is not None
                return {"candidate_id": str(existing["id"]), "created": False}
            repo.append_main_message(
                conn,
                session_id=str(session["id"]),
                role="system",
                content=f"Candidate queued for trigger {trigger_id}",
                payload={"candidate_id": candidate_id, "trigger_id": trigger_id},
            )
            repo.touch_main_session(conn, str(session["id"]))
            return {"candidate_id": candidate_id, "created": True}

    def list_candidates(
        self, *, state: str | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        candidates = [
            _row(row)
            for row in repo.list_candidates(self.db.conn, state=state, limit=limit)
        ]
        now = datetime.now(UTC)
        for candidate in candidates:
            candidate["effective_priority"] = _effective_priority(candidate, now)
        candidates.sort(
            key=lambda item: (
                -int(item["effective_priority"]),
                str(item["created_at"]),
            )
        )
        return candidates

    def candidate_card(self, candidate_id: str) -> dict[str, Any]:
        candidate = repo.get_candidate(self.db.conn, candidate_id)
        if candidate is None:
            raise NotFoundError(f"candidate not found: {candidate_id}")
        trigger = self.service.get_trigger(str(candidate["trigger_id"]))
        thread = self.service.get_thread(str(candidate["thread_id"]))
        payload = _loads(trigger["payload_json"])
        return {
            "candidate": _row(candidate),
            "trigger": _row(trigger),
            "thread": _row(thread),
            "title": payload.get("title") or thread["title"],
            "text": payload.get("body") or "",
        }

    def deliver_candidate(
        self, candidate_id: str, *, timeout_seconds: int = 60
    ) -> dict[str, Any]:
        deadline = _deadline(timeout_seconds)
        with self.db.transaction() as conn:
            candidate = repo.get_candidate(conn, candidate_id)
            if candidate is None:
                raise NotFoundError(f"candidate not found: {candidate_id}")
            if candidate["state"] != "queued":
                raise ConflictError(
                    f"candidate is {candidate['state']}, expected queued"
                )
            if not repo.mark_candidate_delivered(
                conn, candidate_id, deadline=deadline
            ):
                raise ConflictError("candidate could not be delivered")
            card = self.candidate_card(candidate_id)
            repo.append_main_message(
                conn,
                session_id=str(candidate["session_id"]),
                role="system",
                content=str(card["title"]),
                payload={"kind": "candidate", **card},
            )
            repo.touch_main_session(conn, str(candidate["session_id"]), status="active")
            return _row(repo.get_candidate(conn, candidate_id))

    def route(
        self,
        candidate_id: str,
        *,
        kind: str,
        ticket_id: str | None = None,
        note: str | None = None,
        reason: str = "",
    ) -> dict[str, Any]:
        if kind not in ROUTE_KINDS:
            raise ValueError(f"unsupported route kind: {kind}")
        with self.db.transaction() as conn:
            candidate = repo.get_candidate(conn, candidate_id)
            if candidate is None:
                raise NotFoundError(f"candidate not found: {candidate_id}")
            if candidate["state"] == "decided":
                raise ConflictError("candidate already decided")
            trigger_id = str(candidate["trigger_id"])
            if kind == "accept":
                decision = self.service.evaluate(
                    trigger_id,
                    decision="accept",
                    strength=str(candidate["strength"] or "explicit"),
                    reason=reason or "router accept",
                )
                ticket_id = decision.get("ticket_id")
                if decision.get("decision") != "accept" or not ticket_id:
                    kind = "ignore"
                    reason = str(decision.get("reason") or "not admitted")
                    ticket_id = None
            elif kind == "ignore":
                self.service.evaluate(
                    trigger_id,
                    decision="ignore",
                    strength=str(candidate["strength"] or "inferred"),
                    reason=reason or "router ignore",
                )
            elif kind == "attach":
                if not ticket_id:
                    raise ValueError("attach requires ticket_id")
                ticket = self.service.get_ticket(ticket_id)
                if ticket["state"] == "ended":
                    self.service.resume_ticket(ticket_id, actor="router")
                input_id = repo.create_input(
                    conn,
                    ticket_id=ticket_id,
                    trigger_id=trigger_id,
                    payload={"note": note or ""},
                )
                repo.enqueue_effect(
                    conn,
                    kind="delivery",
                    key=f"input:{input_id}",
                    payload={
                        "ticket_id": ticket_id,
                        "trigger_id": trigger_id,
                        "input_id": input_id,
                    },
                )
                ticket_id = ticket["id"]
            else:  # stop
                if not ticket_id:
                    raise ValueError("stop requires ticket_id")
                self.service.stop_ticket(ticket_id, actor="router")
            repo.mark_candidate_decided(conn, candidate_id)
            decision_id = repo.create_route_decision(
                conn,
                candidate_id=candidate_id,
                trigger_id=trigger_id,
                kind=kind,
                ticket_id=ticket_id,
                reason=reason,
                note=note,
            )
            repo.append_main_message(
                conn,
                session_id=str(candidate["session_id"]),
                role="system",
                content=f"Route {kind}",
                payload={
                    "kind": "route_decision",
                    "candidate_id": candidate_id,
                    "route_decision_id": decision_id,
                    "route_kind": kind,
                    "ticket_id": ticket_id,
                    "reason": reason,
                },
            )
            repo.touch_main_session(conn, str(candidate["session_id"]))
            return {
                "candidate_id": candidate_id,
                "route_decision_id": decision_id,
                "kind": kind,
                "ticket_id": ticket_id,
                "reason": reason,
            }

    def auto_route(self, candidate_id: str) -> dict[str, Any]:
        """Route a candidate through the existing gate/assessment, recording a RouteDecision.

        This is the P7.2 bridge: the Router owns the queue/decision record while
        the Eval gate + LLM assessor decide accept/ignore. A later phase moves
        the decision itself into the Main Session.
        """
        with self.db.transaction() as conn:
            candidate = repo.get_candidate(conn, candidate_id)
            if candidate is None:
                raise NotFoundError(f"candidate not found: {candidate_id}")
            if candidate["state"] == "decided":
                decision = repo.get_route_decision_for_candidate(conn, candidate_id)
                decided_ticket = (
                    str(decision["ticket_id"])
                    if decision is not None and decision["ticket_id"]
                    else None
                )
                return {
                    "candidate_id": candidate_id,
                    "kind": str(decision["kind"]) if decision else "ignore",
                    "ticket_id": decided_ticket,
                    "reason": "already decided",
                }
            trigger_id = str(candidate["trigger_id"])
            if candidate["state"] == "queued":
                repo.mark_candidate_delivered(
                    conn,
                    candidate_id,
                    deadline=_deadline(),
                )
        try:
            evaluation = self.service.evaluate_with_policy(trigger_id)
        except Exception as exc:
            unavailable = self._eval_failure(candidate_id, trigger_id, exc)
            if unavailable is not None:
                return unavailable
            raise
        ticket_id = evaluation.get("ticket_id")
        kind = "accept" if evaluation["decision"] == "accept" and ticket_id else "ignore"
        with self.db.transaction() as conn:
            current = repo.get_candidate(conn, candidate_id)
            if current is None:
                raise NotFoundError(f"candidate not found: {candidate_id}")
            if current["state"] == "decided":
                decision = repo.get_route_decision_for_candidate(conn, candidate_id)
                decided_ticket = (
                    str(decision["ticket_id"])
                    if decision is not None and decision["ticket_id"]
                    else ticket_id
                )
                return {
                    "candidate_id": candidate_id,
                    "kind": str(decision["kind"]) if decision else kind,
                    "ticket_id": decided_ticket,
                    "reason": "already decided",
                }
            repo.mark_candidate_decided(conn, candidate_id)
            decision_id = repo.create_route_decision(
                conn,
                candidate_id=candidate_id,
                trigger_id=trigger_id,
                kind=kind,
                ticket_id=ticket_id,
                reason=str(evaluation.get("reason") or ""),
            )
            repo.append_main_message(
                conn,
                session_id=str(current["session_id"]),
                role="system",
                content=f"Auto route {kind}",
                payload={
                    "kind": "route_decision",
                    "candidate_id": candidate_id,
                    "route_decision_id": decision_id,
                    "route_kind": kind,
                    "ticket_id": ticket_id,
                    "eval": evaluation,
                },
            )
            repo.touch_main_session(conn, str(current["session_id"]))
            return {
                "candidate_id": candidate_id,
                "route_decision_id": decision_id,
                "kind": kind,
                "ticket_id": ticket_id,
                "reason": str(evaluation.get("reason") or ""),
                "eval": evaluation,
            }

    def _eval_failure(
        self, candidate_id: str, trigger_id: str, exc: Exception
    ) -> dict[str, Any] | None:
        """Requeue a failed Eval twice, then record it as unavailable.

        Returning None means the caller must re-raise so the durable effect queue
        retries with backoff; a result means the candidate is finally decided.
        """
        with self.db.transaction() as conn:
            candidate = repo.get_candidate(conn, candidate_id)
            if candidate is None or candidate["state"] == "decided":
                return None
            basis = _loads(candidate["basis_json"])
            requeues = int(basis.get("eval_requeues") or 0)
            if requeues < 2:
                basis["eval_requeues"] = requeues + 1
                basis["last_eval_error"] = str(exc)
                repo.requeue_candidate(conn, candidate_id, basis=basis)
                return None
            policy = sa_repo.latest_policy(conn)
            version = (
                int(policy["version"])
                if policy is not None
                else sa_repo.create_policy(conn, mode="observe", rules=[])
            )
            eval_id = sa_repo.create_eval(
                conn,
                thread_id=str(candidate["thread_id"]),
                policy_version=version,
                state="unavailable",
                reason=f"eval unavailable: {exc}",
            )
            repo.mark_candidate_decided(conn, candidate_id)
            decision_id = repo.create_route_decision(
                conn,
                candidate_id=candidate_id,
                trigger_id=trigger_id,
                kind="ignore",
                ticket_id=None,
                reason="eval unavailable",
            )
            repo.append_main_message(
                conn,
                session_id=str(candidate["session_id"]),
                role="system",
                content="Eval unavailable",
                payload={
                    "kind": "route_decision",
                    "candidate_id": candidate_id,
                    "route_decision_id": decision_id,
                    "route_kind": "ignore",
                    "eval_id": eval_id,
                    "reason": "eval unavailable",
                },
            )
            return {
                "candidate_id": candidate_id,
                "route_decision_id": decision_id,
                "kind": "ignore",
                "ticket_id": None,
                "reason": "eval unavailable",
                "eval_id": eval_id,
                "unavailable": True,
            }

    def expire_candidates(self, *, now: str | None = None) -> list[str]:
        """Expire delivered candidates whose decision deadline has passed."""
        stamp = now or utcnow_iso()
        with self.db.transaction() as conn:
            return repo.expire_candidates(conn, now=stamp)

    def route_batch(self, decisions: list[dict[str, Any]]) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for item in decisions:
            try:
                results.append(
                    self.route(
                        str(item["candidate_id"]),
                        kind=str(item["kind"]),
                        ticket_id=item.get("ticket_id"),
                        note=item.get("note"),
                        reason=str(item.get("reason") or ""),
                    )
                )
            except (NotFoundError, ConflictError, ValueError) as exc:
                results.append(
                    {"candidate_id": item.get("candidate_id"), "refused": str(exc)}
                )
        return results

    def list_route_decisions(self, limit: int = 100) -> list[dict[str, Any]]:
        return [
            _row(row) for row in repo.list_route_decisions(self.db.conn, limit=limit)
        ]

    # -------------------------------------------------------------------- effects
    def enqueue_effect(
        self,
        kind: str,
        key: str,
        payload: dict[str, Any] | None = None,
        *,
        due_at: str | None = None,
    ) -> str:
        with self.db.transaction() as conn:
            return repo.enqueue_effect(
                conn, kind=kind, key=key, payload=payload, due_at=due_at
            )

    def due_effects(self, *, now: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        stamp = now or utcnow_iso()
        return [
            _row(row)
            for row in repo.due_effects(self.db.conn, now=stamp, limit=limit)
        ]

    # --------------------------------------------------------------------- inputs
    def create_input(
        self,
        ticket_id: str,
        *,
        assignment_id: str | None = None,
        trigger_id: str | None = None,
        kind: str = "trigger",
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            input_id = repo.create_input(
                conn,
                ticket_id=ticket_id,
                assignment_id=assignment_id,
                trigger_id=trigger_id,
                kind=kind,
                payload=payload,
            )
            repo.enqueue_effect(
                conn,
                kind="delivery",
                key=f"input:{input_id}",
                payload={
                    "ticket_id": ticket_id,
                    "trigger_id": trigger_id or "",
                    "input_id": input_id,
                },
            )
            return _row(repo.get_input(conn, input_id))

    def list_inputs(self, ticket_id: str) -> list[dict[str, Any]]:
        return [_row(row) for row in repo.list_inputs(self.db.conn, ticket_id)]

    def list_effects(
        self, *, state: str | None = None, kind: str | None = None, limit: int = 200
    ) -> list[dict[str, Any]]:
        return [
            _row(row)
            for row in repo.list_effects(
                self.db.conn, state=state, kind=kind, limit=limit
            )
        ]


def _candidate_by_trigger(conn: Any, trigger_id: str) -> Any:
    return repo.get_candidate_by_trigger(conn, trigger_id)


def _deadline(seconds: int = 60) -> str:
    return (
        datetime.now(UTC) + timedelta(seconds=seconds)
    ).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _effective_priority(candidate: dict[str, Any], now: datetime) -> int:
    """Aging: +1 effective priority per 10 minutes waiting, capped at +50."""
    priority = int(candidate.get("priority") or 0)
    if candidate.get("state") not in {"queued", "delivered"}:
        return priority
    created = candidate.get("created_at")
    if not created:
        return priority
    try:
        created_at = datetime.fromisoformat(str(created).replace("Z", "+00:00"))
        age_minutes = max(0.0, (now - created_at).total_seconds() / 60)
    except ValueError:
        return priority
    return priority + min(50, int(age_minutes // 10))


def _loads(value: str | None) -> dict[str, Any]:
    if not value:
        return {}
    parsed = json.loads(value)
    return parsed if isinstance(parsed, dict) else {}


def _row(row: Any) -> dict[str, Any]:
    if row is None:
        return {}
    value = dict(row)
    for key in ("payload_json", "basis_json", "metadata_json"):
        if key in value and isinstance(value[key], str):
            with contextlib.suppress(Exception):
                value[key.removesuffix("_json")] = json.loads(value[key])
    return value
