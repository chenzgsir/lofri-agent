"""Durable effects execution for the Router (P7.4).

Launch: start the Executor Thread for an Assignment.
Delivery: hand a queued ticket Input to the Executor Session.
Assessment: route a queued candidate through the evaluator.
Outbound: re-send a stored reply through its Source channel.

Stored work first: an effect stays pending until its side effect is durably
acknowledged, so a crash in between re-runs it (at-least-once). Failures retry
with exponential backoff; three consecutive failures raise a system problem.

The runner is intentionally callback-based so the server can own RunManager
and message delivery while tests can inject fakes.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from lofri.store import repo_router as repo
from lofri.store import repo_superagent as sa_repo
from lofri.store.db import Database
from lofri.superagent.router import RouterEngine
from lofri.timeutil import utcnow_iso

MAX_ATTEMPTS = 3
_BACKOFF = {"default": (2.0, 60.0), "outbound": (5.0, 300.0)}


def _retry_at(now: str, attempts: int, kind: str) -> str:
    base, cap = _BACKOFF.get(kind, _BACKOFF["default"])
    seconds = min(cap, base * (2 ** max(0, attempts - 1)))
    start = datetime.fromisoformat(now.replace("Z", "+00:00"))
    return (
        (start + timedelta(seconds=seconds))
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


class EffectRunner:
    def __init__(
        self,
        db: Database,
        router: RouterEngine,
        *,
        launch: Callable[[str], Any] | None = None,
        deliver: Callable[[str, str], str | None] | None = None,
        can_launch: Callable[[str], bool] | None = None,
        send_outbound: Callable[[str], Any] | None = None,
    ) -> None:
        self.db = db
        self.router = router
        self.launch = launch
        self.deliver = deliver
        self.can_launch = can_launch
        self.send_outbound = send_outbound

    def run_due(
        self, *, limit: int = 50, now: str | None = None
    ) -> list[dict[str, Any]]:
        stamp = now or utcnow_iso()
        effects = self.router.due_effects(now=stamp, limit=limit)
        results: list[dict[str, Any]] = []
        for effect in effects:
            effect_id = str(effect["id"])
            kind = str(effect["kind"])
            payload = effect.get("payload") or {}
            attempts = int(effect.get("attempts") or 0)
            try:
                deferred = self._run(kind, payload, stamp)
            except Exception as exc:
                results.append(
                    self._fail(effect_id, kind, payload, attempts, str(exc), stamp)
                )
                continue
            if deferred:
                with self.db.transaction() as conn:
                    repo.defer_effect(
                        conn, effect_id, due_at=_retry_at(stamp, 1, kind)
                    )
                results.append(
                    {"effect_id": effect_id, "kind": kind, "ok": True, "deferred": True}
                )
                continue
            with self.db.transaction() as conn:
                repo.mark_effect(conn, effect_id, state="done")
            results.append({"effect_id": effect_id, "kind": kind, "ok": True})
        return results

    def _run(self, kind: str, payload: dict[str, Any], stamp: str) -> bool:
        """Execute one effect; return True when it must be postponed."""
        if kind == "launch":
            thread_id = str(payload.get("executor_thread_id") or "")
            if not thread_id or self.launch is None:
                raise RuntimeError("launch handler or executor thread missing")
            if self.can_launch is not None and not self.can_launch(thread_id):
                return True
            self.launch(thread_id)
            return False
        if kind == "delivery":
            return self._deliver(payload, stamp)
        if kind == "assessment":
            candidate_id = str(payload.get("candidate_id") or "")
            if not candidate_id:
                raise RuntimeError("assessment candidate missing")
            self.router.auto_route(candidate_id)
            return False
        if kind == "relay":
            session = self.router.ensure_main_session()
            report_kind = str(payload.get("kind") or "report")
            summary = str(payload.get("summary") or "")
            with self.db.transaction() as conn:
                repo.append_main_message(
                    conn,
                    session_id=str(session["id"]),
                    role="system",
                    content=f"Worker report {report_kind}: {summary}",
                    payload={
                        **payload,
                        "kind": "worker_report",
                        "report_kind": report_kind,
                    },
                )
            return False
        if kind == "outbound":
            return self._send_outbound(payload)
        raise RuntimeError(f"unknown effect kind: {kind}")

    def _deliver(self, payload: dict[str, Any], stamp: str) -> bool:
        ticket_id = str(payload.get("ticket_id") or "")
        trigger_id = str(payload.get("trigger_id") or "")
        if not ticket_id or self.deliver is None:
            raise RuntimeError("delivery handler or ticket missing")
        inputs = self.router.list_inputs(ticket_id)
        undelivered = [item for item in inputs if not item.get("delivered_at")]
        input_id = str(payload.get("input_id") or "")
        match = next(
            (
                item
                for item in undelivered
                if (
                    str(item["id"]) == input_id
                    if input_id
                    else item.get("trigger_id") == trigger_id
                )
            ),
            None,
        )
        if match is None:
            raise RuntimeError("no undelivered input")
        # Per-Ticket ordering: an older Input must reach the Executor first.
        if str(undelivered[0]["id"]) != str(match["id"]):
            return True
        resume_thread_id = self.deliver(ticket_id, str(match["id"]))
        with self.db.transaction() as conn:
            repo.mark_input_delivered(conn, str(match["id"]))
            if resume_thread_id:
                repo.enqueue_effect(
                    conn,
                    kind="launch",
                    key=f"resume:{match['id']}",
                    payload={
                        "ticket_id": ticket_id,
                        "input_id": str(match["id"]),
                        "executor_thread_id": resume_thread_id,
                    },
                )
        return False

    def _send_outbound(self, payload: dict[str, Any]) -> bool:
        outbound_id = str(payload.get("outbound_id") or "")
        if not outbound_id:
            raise RuntimeError("outbound message missing")
        if self.send_outbound is None:
            return True
        self.send_outbound(outbound_id)
        return False

    def _fail(
        self,
        effect_id: str,
        kind: str,
        payload: dict[str, Any],
        attempts: int,
        error: str,
        stamp: str,
    ) -> dict[str, Any]:
        used = attempts + 1
        exhausted = used >= MAX_ATTEMPTS
        with self.db.transaction() as conn:
            repo.mark_effect(
                conn,
                effect_id,
                state="failed" if exhausted else "pending",
                error=error,
                due_at=_retry_at(stamp, used, kind),
            )
            if exhausted:
                sa_repo.add_event(
                    conn,
                    ticket_id=payload.get("ticket_id") or None,
                    thread_id=None,
                    type="system.problem",
                    payload={
                        "effect_id": effect_id,
                        "kind": kind,
                        "attempts": used,
                        "error": error,
                    },
                )
        return {
            "effect_id": effect_id,
            "kind": kind,
            "ok": False,
            "error": error,
            "attempts": used,
            "failed": exhausted,
        }