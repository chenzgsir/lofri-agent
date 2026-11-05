"""Step repository: intent/result two-phase rows and checkpoint queries."""

from __future__ import annotations

import hashlib
import sqlite3

from lofri.ids import new_id
from lofri.timeutil import utcnow_iso


def step_key(thread_id: str, step_no: int, attempt: int) -> str:
    return hashlib.sha256(f"{thread_id}|{step_no}|{attempt}".encode()).hexdigest()


def begin_step(
    conn: sqlite3.Connection,
    *,
    thread_id: str,
    step_no: int,
    attempt: int,
    phase: str = "llm",
    now: str | None = None,
) -> str:
    now = now or utcnow_iso()
    key = step_key(thread_id, step_no, attempt)
    candidate_id = new_id("st")
    conn.execute(
        """
        INSERT INTO steps (
            id, thread_id, step_no, attempt, phase, status, idempotency_key, started_at
        )
        VALUES (?, ?, ?, ?, ?, 'running', ?, ?)
        ON CONFLICT(thread_id, step_no, attempt) DO UPDATE SET
            phase = excluded.phase,
            status = 'running',
            started_at = excluded.started_at,
            ended_at = NULL
        """,
        (candidate_id, thread_id, step_no, attempt, phase, key, now),
    )
    row = conn.execute(
        "SELECT id FROM steps WHERE thread_id = ? AND step_no = ? AND attempt = ?",
        (thread_id, step_no, attempt),
    ).fetchone()
    if row is None:  # pragma: no cover - defensive
        raise RuntimeError("step upsert did not produce a row")
    return str(row["id"])


def finish_step(
    conn: sqlite3.Connection,
    *,
    thread_id: str,
    step_no: int,
    attempt: int,
    status: str = "succeeded",
    output_json: str | None = None,
    now: str | None = None,
) -> bool:
    cursor = conn.execute(
        """
        UPDATE steps SET status = ?, output_json = COALESCE(?, output_json), ended_at = ?
        WHERE thread_id = ? AND step_no = ? AND attempt = ?
        """,
        (status, output_json, now or utcnow_iso(), thread_id, step_no, attempt),
    )
    return cursor.rowcount == 1


def last_finished_step(conn: sqlite3.Connection, thread_id: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(step_no), 0) AS n FROM steps"
        " WHERE thread_id = ? AND status = 'succeeded'",
        (thread_id,),
    ).fetchone()
    return int(row["n"]) if row else 0


def interrupt_running(
    conn: sqlite3.Connection, thread_id: str, now: str | None = None
) -> list[int]:
    rows = conn.execute(
        "SELECT step_no FROM steps WHERE thread_id = ? AND status = 'running'",
        (thread_id,),
    ).fetchall()
    step_numbers = [int(row["step_no"]) for row in rows]
    if step_numbers:
        conn.execute(
            "UPDATE steps SET status = 'interrupted', ended_at = ?"
            " WHERE thread_id = ? AND status = 'running'",
            (now or utcnow_iso(), thread_id),
        )
    return step_numbers


def list_steps(conn: sqlite3.Connection, thread_id: str) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM steps WHERE thread_id = ? ORDER BY step_no, attempt",
            (thread_id,),
        ).fetchall()
    )


def get_step(conn: sqlite3.Connection, step_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM steps WHERE id = ?", (step_id,)).fetchone()
