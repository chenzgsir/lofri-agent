"""Thread repository."""

from __future__ import annotations

import sqlite3
from typing import Any

from lofri.ids import new_id
from lofri.timeutil import utcnow_iso


def create_thread(
    conn: sqlite3.Connection,
    *,
    project_id: str,
    title: str,
    input_json: str,
    priority: int = 1,
    budget_tokens: int = 200_000,
    max_wall_seconds: int = 1800,
    idempotency_key: str | None = None,
    workspace_dir: str | None = None,
    thread_id: str | None = None,
    now: str | None = None,
) -> str:
    thread_id = thread_id or new_id("th")
    now = now or utcnow_iso()
    conn.execute(
        """
        INSERT INTO threads (
            id, project_id, title, status, priority, input_json,
            budget_tokens, max_wall_seconds, idempotency_key,
            workspace_dir, created_at, updated_at
        ) VALUES (?, ?, ?, 'PENDING', ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            thread_id,
            project_id,
            title,
            priority,
            input_json,
            budget_tokens,
            max_wall_seconds,
            idempotency_key,
            workspace_dir,
            now,
            now,
        ),
    )
    return thread_id


def update_env_dir(conn: sqlite3.Connection, thread_id: str, env_dir: str) -> None:
    conn.execute("UPDATE threads SET env_dir = ? WHERE id = ?", (env_dir, thread_id))


def get_thread(conn: sqlite3.Connection, thread_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM threads WHERE id = ?", (thread_id,)).fetchone()


def get_thread_with_project(conn: sqlite3.Connection, thread_id: str) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT COALESCE(t.workspace_dir, p.workspace_dir) AS workspace_dir,
               p.name AS project_name, t.*
        FROM threads t JOIN projects p ON p.id = t.project_id
        WHERE t.id = ?
        """,
        (thread_id,),
    ).fetchone()


def list_threads(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    project_id: str | None = None,
    limit: int = 50,
) -> list[sqlite3.Row]:
    sql = "SELECT * FROM threads"
    clauses: list[str] = []
    params: list[Any] = []
    if status:
        clauses.append("status = ?")
        params.append(status)
    if project_id:
        clauses.append("project_id = ?")
        params.append(project_id)
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY created_at DESC LIMIT ?"
    params.append(limit)
    return list(conn.execute(sql, tuple(params)).fetchall())


def next_seq(conn: sqlite3.Connection, thread_id: str, now: str | None = None) -> int:
    row = conn.execute("SELECT last_seq FROM threads WHERE id = ?", (thread_id,)).fetchone()
    if row is None:
        raise LookupError(f"thread not found: {thread_id}")
    seq = int(row["last_seq"]) + 1
    conn.execute(
        "UPDATE threads SET last_seq = ?, updated_at = ? WHERE id = ?",
        (seq, now or utcnow_iso(), thread_id),
    )
    return seq


def update_status_cas(
    conn: sqlite3.Connection,
    thread_id: str,
    from_status: str,
    to_status: str,
    *,
    now: str | None = None,
    error: str | None = None,
    set_started: bool = False,
    set_ended: bool = False,
    attempt: int | None = None,
) -> bool:
    fields = ["status = ?", "updated_at = ?"]
    params: list[Any] = [to_status, now or utcnow_iso()]
    if error is not None:
        fields.append("error = ?")
        params.append(error)
    if set_started:
        fields.append("started_at = COALESCE(started_at, ?)")
        params.append(now or utcnow_iso())
    if set_ended:
        fields.append("ended_at = ?")
        params.append(now or utcnow_iso())
    if attempt is not None:
        fields.append("attempt = ?")
        params.append(attempt)
    params.extend([thread_id, from_status])
    cursor = conn.execute(
        f"UPDATE threads SET {', '.join(fields)} WHERE id = ? AND status = ?",
        tuple(params),
    )
    return cursor.rowcount == 1


def set_summary(conn: sqlite3.Connection, thread_id: str, summary: str) -> None:
    conn.execute(
        "UPDATE threads SET summary = ?, updated_at = ? WHERE id = ?",
        (summary, utcnow_iso(), thread_id),
    )


def set_last_step(conn: sqlite3.Connection, thread_id: str, step_no: int) -> None:
    conn.execute(
        "UPDATE threads SET last_step_no = MAX(last_step_no, ?), updated_at = ? WHERE id = ?",
        (step_no, utcnow_iso(), thread_id),
    )
