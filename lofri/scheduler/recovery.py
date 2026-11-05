"""Crash recovery: reclaim orphaned leases and re-queue threads at their last checkpoint."""

from __future__ import annotations

import sqlite3

from lofri.events.models import EventType
from lofri.store import repo_events, repo_leases, repo_steps, repo_threads, repo_tool_calls
from lofri.store.db import Database
from lofri.timeutil import utcnow_iso


def recover(
    db: Database,
    *,
    force: bool = False,
    max_attempts: int = 3,
    now: str | None = None,
) -> list[str]:
    """Recover threads whose worker lease expired (or all, when ``force``).

    Steps interrupted in-flight become ``interrupted``; running tool calls become
    ``unknown`` (never retried blindly). Threads return to PENDING while attempts
    remain, otherwise they fail.
    """
    moment = now or utcnow_iso()
    recovered: list[str] = []
    with db.transaction() as conn:
        leases = repo_leases.expired(conn, now=moment, include_all=force)
        for lease in leases:
            resource = str(lease["resource"])
            if not resource.startswith("thread:"):
                repo_leases.release(conn, resource)
                continue
            thread_id = resource.split(":", 1)[1]
            if _recover_thread(conn, thread_id, max_attempts=max_attempts, now=moment):
                recovered.append(thread_id)
            repo_leases.release(conn, resource)
        if force:
            rows = conn.execute(
                """
                SELECT t.id FROM threads t
                WHERE t.status = 'RUNNING'
                  AND NOT EXISTS (SELECT 1 FROM leases l WHERE l.resource = 'thread:' || t.id)
                """
            ).fetchall()
            for row in rows:
                thread_id = str(row["id"])
                if _recover_thread(conn, thread_id, max_attempts=max_attempts, now=moment):
                    recovered.append(thread_id)
    return recovered


def _recover_thread(
    conn: sqlite3.Connection,
    thread_id: str,
    *,
    max_attempts: int,
    now: str,
) -> bool:
    thread = repo_threads.get_thread(conn, thread_id)
    if thread is None:
        return False
    if thread["status"] not in {"RUNNING", "WAITING_APPROVAL", "WAITING_INPUT", "SUSPENDED"}:
        return False

    interrupted = repo_steps.interrupt_running(conn, thread_id, now)
    unknown_calls = repo_tool_calls.mark_running_unknown(conn, thread_id, now)

    if interrupted:
        repo_events.append_event(
            conn,
            thread_id=thread_id,
            type=EventType.STEP_INTERRUPTED,
            actor="reconciler",
            payload={"steps": interrupted, "reason": "worker_lost"},
            now=now,
        )
    if unknown_calls:
        repo_events.append_event(
            conn,
            thread_id=thread_id,
            type=EventType.TOOL_CALL_UNKNOWN,
            actor="reconciler",
            payload={
                "tool_call_ids": unknown_calls,
                "warning": "side effect unknown after crash; verify before repeating",
            },
            now=now,
        )

    if thread["status"] != "RUNNING":
        # Waiting states have no worker by design; recovery is a no-op for them.
        return bool(interrupted or unknown_calls)

    attempt = int(thread["attempt"])
    exhausted = attempt >= max_attempts
    target = "FAILED" if exhausted else "PENDING"
    ok = repo_threads.update_status_cas(
        conn,
        thread_id,
        "RUNNING",
        target,
        error="attempts exhausted after crash" if exhausted else None,
        set_ended=exhausted,
        attempt=attempt,
        now=now,
    )
    if not ok:
        return False
    repo_events.append_event(
        conn,
        thread_id=thread_id,
        type=EventType.SCHEDULER_RECOVERED,
        actor="reconciler",
        payload={
            "from": "RUNNING",
            "to": target,
            "attempt": attempt,
            "interrupted_steps": interrupted,
            "unknown_tool_calls": unknown_calls,
        },
        now=now,
    )
    if exhausted:
        repo_events.append_event(
            conn,
            thread_id=thread_id,
            type=EventType.THREAD_FAILED,
            actor="reconciler",
            payload={"error": "attempts exhausted after crash"},
            now=now,
        )
    return True
