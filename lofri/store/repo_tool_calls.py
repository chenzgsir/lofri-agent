"""Tool-call repository (S0 only needs recovery bookkeeping)."""

from __future__ import annotations

import sqlite3

from lofri.timeutil import utcnow_iso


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
