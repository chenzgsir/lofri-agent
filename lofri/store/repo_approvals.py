"""Approval repository: pending human decisions for risky tool calls."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from lofri.ids import new_id
from lofri.timeutil import utcnow_iso


def create_approval(
    conn: sqlite3.Connection,
    *,
    thread_id: str,
    tool_call_id: str,
    kind: str = "tool",
    request: dict[str, Any] | None = None,
    expires_at: str | None = None,
    now: str | None = None,
) -> str:
    approval_id = new_id("apv")
    conn.execute(
        """
        INSERT INTO approvals (
            id, thread_id, tool_call_id, kind, request_json, status,
            expires_at, created_at
        ) VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)
        """,
        (
            approval_id,
            thread_id,
            tool_call_id,
            kind,
            json.dumps(request or {}, ensure_ascii=False),
            expires_at,
            now or utcnow_iso(),
        ),
    )
    return approval_id


def get_approval(conn: sqlite3.Connection, approval_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()


def list_approvals(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    thread_id: str | None = None,
    require_parked_thread: bool = False,
) -> list[sqlite3.Row]:
    sql = "SELECT * FROM approvals"
    clauses: list[str] = []
    params: list[Any] = []
    if status:
        clauses.append("status = ?")
        params.append(status)
    if thread_id:
        clauses.append("thread_id = ?")
        params.append(thread_id)
    if require_parked_thread:
        # A pending approval is only decidable while its thread is parked.
        clauses.append(
            "EXISTS (SELECT 1 FROM threads t"
            " WHERE t.id = approvals.thread_id AND t.status = 'WAITING_APPROVAL')"
        )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY created_at DESC"
    return list(conn.execute(sql, tuple(params)).fetchall())


def expire_pending(
    conn: sqlite3.Connection,
    thread_id: str,
    *,
    reason: str,
    now: str | None = None,
) -> list[sqlite3.Row]:
    """Withdraw every pending approval of a thread (e.g. when it is cancelled)."""
    rows = list(
        conn.execute(
            "SELECT id, tool_call_id FROM approvals"
            " WHERE thread_id = ? AND status = 'pending'",
            (thread_id,),
        ).fetchall()
    )
    if not rows:
        return []
    stamp = now or utcnow_iso()
    conn.execute(
        """
        UPDATE approvals
        SET status = 'expired', decided_by = 'system', decided_at = ?, reason = ?
        WHERE thread_id = ? AND status = 'pending'
        """,
        (stamp, reason, thread_id),
    )
    return rows


def decide(
    conn: sqlite3.Connection,
    approval_id: str,
    *,
    decision: str,
    reviewer: str = "user",
    reason: str | None = None,
    now: str | None = None,
) -> bool:
    cursor = conn.execute(
        """
        UPDATE approvals
        SET status = ?, decided_by = ?, decided_at = ?, reason = ?
        WHERE id = ? AND status = 'pending'
        """,
        (
            "approved" if decision == "approve" else "rejected",
            reviewer,
            now or utcnow_iso(),
            reason,
            approval_id,
        ),
    )
    return cursor.rowcount == 1
