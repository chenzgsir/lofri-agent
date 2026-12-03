"""Crash recovery: reclaim orphaned leases and re-queue threads at their last checkpoint."""

from __future__ import annotations

import sqlite3

from lofri.events.models import EventType
from lofri.store import (
    repo_async_jobs,
    repo_events,
    repo_leases,
    repo_messages,
    repo_steps,
    repo_threads,
    repo_tool_calls,
)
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
    unknown_jobs = repo_async_jobs.mark_running_unknown(conn, thread_id, now)
    if unknown_jobs:
        repo_events.append_event(
            conn,
            thread_id=thread_id,
            type=EventType.TOOL_JOB_UNKNOWN,
            actor="reconciler",
            payload={"job_ids": unknown_jobs, "reason": "worker_lost"},
            now=now,
        )
        repo_messages.append_message(
            conn,
            thread_id=thread_id,
            role="system",
            content=(
                f"Background tool jobs {', '.join(unknown_jobs)} were interrupted; their "
                "outcomes are unknown. Inspect current state with read-only tools and obtain "
                "approval before repeating any side effect."
            ),
            now=now,
        )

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
        for call in repo_tool_calls.list_unknown(conn, thread_id):
            call_id = call["tool_call_id"]
            if not call_id or repo_messages.has_tool_result(
                conn, thread_id, str(call_id)
            ):
                continue
            repo_messages.append_message(
                conn,
                thread_id=thread_id,
                role="tool",
                content=(
                    f"Tool call {call_id} ({call['tool_name']}) was interrupted after "
                    "it started; its side effect is unknown. Do not assume success or "
                    "repeat it automatically. Inspect current state with read-only "
                    "tools and obtain approval before any write."
                ),
                tool_call_id=str(call_id),
                now=now,
            )

    if thread["status"] != "RUNNING":
        # Waiting states have no worker by design; recovery is a no-op for them.
        return bool(interrupted or unknown_calls)

    attempt = int(thread["attempt"])
    crash_attempts = max(
        1, repo_events.count_claims_since_run_restart(conn, thread_id)
    )
    exhausted = crash_attempts >= max_attempts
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
            "crash_attempts": crash_attempts,
            "interrupted_steps": interrupted,
            "unknown_tool_calls": unknown_calls,
            "unknown_async_jobs": unknown_jobs,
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
