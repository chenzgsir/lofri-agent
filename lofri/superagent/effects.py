"""Durable effects execution for the Router (P7.4).

Launch: start the Executor Thread for an Assignment.
Delivery: hand a queued ticket Input to the Executor Session.
Assessment: route a queued candidate through the evaluator.

The runner is intentionally callback-based so the server can own RunManager
and message delivery while tests can inject fakes.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from lofri.store import repo_router as repo
from lofri.store.db import Database
from lofri.superagent.router import RouterEngine


class EffectRunner:
    def __init__(
        self,
        db: Database,
        router: RouterEngine,
        *,
        launch: Callable[[str], Any] | None = None,
        deliver: Callable[[str, str], Any] | None = None,
        can_launch: Callable[[str], bool] | None = None,
    ) -> None:
        self.db = db
        self.router = router
        self.launch = launch
        self.deliver = deliver
        self.can_launch = can_launch

    def run_due(self, *, limit: int = 50) -> list[dict[str, Any]]:
        effects = self.router.due_effects(limit=limit)
        results: list[dict[str, Any]] = []
        for effect in effects:
            effect_id = str(effect["id"])
            kind = str(effect["kind"])
            payload = effect.get("payload") or {}
            try:
                if kind == "launch":
                    thread_id = str(payload.get("executor_thread_id") or "")
                    if not thread_id or self.launch is None:
                        raise RuntimeError("launch handler or executor thread missing")
                    if self.can_launch is not None and not self.can_launch(
                        thread_id
                    ):
                        results.append(
                            {
                                "effect_id": effect_id,
                                "kind": kind,
                                "ok": True,
                                "deferred": True,
                            }
                        )
                        continue
                    self.launch(thread_id)
                elif kind == "delivery":
                    ticket_id = str(payload.get("ticket_id") or "")
                    trigger_id = str(payload.get("trigger_id") or "")
                    if not ticket_id or self.deliver is None:
                        raise RuntimeError("delivery handler or ticket missing")
                    inputs = self.router.list_inputs(ticket_id)
                    match = next(
                        (
                            item
                            for item in inputs
                            if item.get("trigger_id") == trigger_id
                            and not item.get("delivered_at")
                        ),
                        None,
                    )
                    if match is None:
                        raise RuntimeError("no undelivered input")
                    self.deliver(ticket_id, str(match["id"]))
                    with self.db.transaction() as conn:
                        repo.mark_input_delivered(conn, str(match["id"]))
                elif kind == "assessment":
                    candidate_id = str(payload.get("candidate_id") or "")
                    if not candidate_id:
                        raise RuntimeError("assessment candidate missing")
                    self.router.auto_route(candidate_id)
                elif kind == "relay":
                    session = self.router.ensure_main_session()
                    report_kind = str(payload.get("kind") or "report")
                    summary = str(payload.get("summary") or "")
                    with self.db.transaction() as conn:
                        repo.append_main_message(
                            conn,
                            session_id=str(session["id"]),
                            role="system",
                            content=f"Worker report {report_kind}: {summary}",
                            payload={"kind": "worker_report", **payload},
                        )
                else:
                    raise RuntimeError(f"unknown effect kind: {kind}")
            except Exception as exc:
                with self.db.transaction() as conn:
                    repo.mark_effect(conn, effect_id, state="failed", error=str(exc))
                results.append(
                    {"effect_id": effect_id, "kind": kind, "ok": False, "error": str(exc)}
                )
            else:
                with self.db.transaction() as conn:
                    repo.mark_effect(conn, effect_id, state="done")
                results.append({"effect_id": effect_id, "kind": kind, "ok": True})
        return results
