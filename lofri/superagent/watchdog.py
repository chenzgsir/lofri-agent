"""External watchdog (DSH 007): observe durable state, never execute work.

The watchdog is deliberately read-only. It reports what is stuck so a person or
the Router can act; recovery and retries stay with the effect queue and the
lease recovery loop.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from lofri.store import repo_router
from lofri.store import repo_superagent as repo
from lofri.store.db import Database
from lofri.timeutil import utcnow_iso

PERSON_STAGES = frozenset(
    {
        "person/review",
        "person/blocked",
        "person/failed",
        "person/answer",
        "person/delivery",
    }
)
_WORKING_STAGES = frozenset({"working/queued", "working", "idle"})


def _age_seconds(stamp: Any, now: datetime) -> float | None:
    if not stamp:
        return None
    try:
        parsed = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    return max(0.0, (now - parsed).total_seconds())


class Watchdog:
    def __init__(
        self,
        db: Database,
        *,
        effect_stale_s: float = 300.0,
        person_wait_s: float = 3600.0,
        assignment_stale_s: float = 1800.0,
        unassigned_s: float = 600.0,
    ) -> None:
        self.db = db
        self.effect_stale_s = effect_stale_s
        self.person_wait_s = person_wait_s
        self.assignment_stale_s = assignment_stale_s
        self.unassigned_s = unassigned_s

    def inspect(self, *, now: str | None = None) -> dict[str, Any]:
        stamp = now or utcnow_iso()
        moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        conn = self.db.conn
        findings: list[dict[str, Any]] = []

        for effect in repo_router.list_effects(conn, state="failed"):
            findings.append(
                {
                    "kind": "effect_failed",
                    "effect_id": str(effect["id"]),
                    "effect_kind": str(effect["kind"]),
                    "attempts": int(effect["attempts"]),
                    "detail": str(effect["last_error"] or ""),
                }
            )
        for effect in repo_router.list_effects(conn, state="pending"):
            age = _age_seconds(effect["due_at"], moment)
            if age is not None and age > self.effect_stale_s:
                findings.append(
                    {
                        "kind": "effect_stuck",
                        "effect_id": str(effect["id"]),
                        "effect_kind": str(effect["kind"]),
                        "age_seconds": round(age, 3),
                        "detail": str(effect["last_error"] or "never run"),
                    }
                )

        for ticket in repo.list_tickets(conn, state="open", limit=500):
            ticket_id = str(ticket["id"])
            stage = str(ticket["stage"])
            age = _age_seconds(ticket["updated_at"], moment)
            if stage in PERSON_STAGES and age is not None and age > self.person_wait_s:
                findings.append(
                    {
                        "kind": "person_waiting",
                        "ticket_id": ticket_id,
                        "stage": stage,
                        "age_seconds": round(age, 3),
                        "detail": ticket["title"],
                    }
                )
            assignments = repo.list_assignments(conn, ticket_id)
            active = [
                item for item in assignments if item["state"] in {"pending", "running"}
            ]
            if (
                not active
                and stage in _WORKING_STAGES
                and age is not None
                and age > self.unassigned_s
            ):
                findings.append(
                    {
                        "kind": "ticket_unassigned",
                        "ticket_id": ticket_id,
                        "stage": stage,
                        "age_seconds": round(age, 3),
                        "detail": ticket["title"],
                    }
                )
            for assignment in active:
                started = _age_seconds(
                    assignment["started_at"] or assignment["created_at"], moment
                )
                if started is not None and started > self.assignment_stale_s:
                    findings.append(
                        {
                            "kind": "assignment_stale",
                            "ticket_id": ticket_id,
                            "assignment_id": str(assignment["id"]),
                            "age_seconds": round(started, 3),
                            "detail": str(assignment["state"]),
                        }
                    )

        for candidate in repo_router.list_candidates(conn, state="expired"):
            findings.append(
                {
                    "kind": "candidate_expired",
                    "candidate_id": str(candidate["id"]),
                    "trigger_id": str(candidate["trigger_id"]),
                    "detail": "delivered candidate was never decided",
                }
            )

        return {"checked_at": stamp, "healthy": not findings, "findings": findings}