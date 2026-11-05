"""Tool-call repository: intent/result rows for audit and approval resolution."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from lofri.ids import new_id
from lofri.timeutil import utcnow_iso


def create_tool_call(
    conn: sqlite3.Connection,
    *,
    thread_id: str,
    step_id: str | None,
    tool_name: str,
    args: dict[str, Any],
    status: str,
    risk: str,
    tool_call_id: str | None = None,
    approval_id: str | None = None,
    now: str | None = None,
) -> str:
    call_row_id = new_id("tc")
    conn.execute(
        """
        INSERT INTO tool_calls (
            id, thread_id, step_id, tool_name, args_json, status, risk,
            approval_id, tool_call_id, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            call_row_id,
            thread_id,
            step_id,
            tool_name,
            json.dumps(args, ensure_ascii=False),
            status,
            risk,
            approval_id,
            tool_call_id,
            now or utcnow_iso(),
        ),
    )
    return call_row_id


def get_tool_call(conn: sqlite3.Connection, call_row_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM tool_calls WHERE id = ?", (call_row_id,)).fetchone()


def get_by_call_id(conn: sqlite3.Connection, tool_call_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM tool_calls WHERE tool_call_id = ? ORDER BY created_at DESC LIMIT 1",
        (tool_call_id,),
    ).fetchone()


def set_status(
    conn: sqlite3.Connection,
    call_row_id: str,
    status: str,
    *,
    result: dict[str, Any] | None = None,
    error: str | None = None,
    approval_id: str | None = None,
    now: str | None = None,
) -> bool:
    fields = ["status = ?", "ended_at = ?"]
    params: list[Any] = [status, now or utcnow_iso()]
    if result is not None:
        fields.append("result_json = ?")
        params.append(json.dumps(result, ensure_ascii=False))
    if error is not None:
        fields.append("error = ?")
        params.append(error)
    if approval_id is not None:
        fields.append("approval_id = ?")
        params.append(approval_id)
    params.append(call_row_id)
    cursor = conn.execute(f"UPDATE tool_calls SET {', '.join(fields)} WHERE id = ?", tuple(params))
    return cursor.rowcount == 1


def list_pending(conn: sqlite3.Connection, thread_id: str | None = None) -> list[sqlite3.Row]:
    sql = "SELECT * FROM tool_calls WHERE status IN ('proposed','awaiting_approval')"
    params: list[Any] = []
    if thread_id:
        sql += " AND thread_id = ?"
        params.append(thread_id)
    sql += " ORDER BY created_at"
    return list(conn.execute(sql, tuple(params)).fetchall())


def list_for_thread(conn: sqlite3.Connection, thread_id: str) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM tool_calls WHERE thread_id = ? ORDER BY created_at",
            (thread_id,),
        ).fetchall()
    )


def mark_running_unknown(
    conn: sqlite3.Connection, thread_id: str, now: str | None = None
) -> list[str]:
    """A process died while a tool ran: its side effect is unknown, never retry blindly."""
    rows = conn.execute(
        "SELECT id FROM tool_calls WHERE thread_id = ? AND status = 'running'",
        (thread_id,),
    ).fetchall()
    ids = [str(row["id"]) for row in rows]
    if ids:
        conn.execute(
            "UPDATE tool_calls SET status = 'unknown', ended_at = ?"
            " WHERE thread_id = ? AND status = 'running'",
            (now or utcnow_iso(), thread_id),
        )
    return ids
