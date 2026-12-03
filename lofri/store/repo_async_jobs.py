"""Persistence for parent-process asynchronous tool jobs."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from lofri.ids import new_id
from lofri.timeutil import utcnow_iso


def create_job(
    conn: sqlite3.Connection,
    *,
    thread_id: str,
    tool_call_id: str,
    owner: str,
    tool_name: str,
    args: dict[str, Any],
    now: str | None = None,
) -> str:
    job_id = new_id("job")
    stamp = now or utcnow_iso()
    conn.execute(
        """
        INSERT INTO async_tool_jobs (
            id, thread_id, tool_call_id, owner, tool_name, args_json,
            state, created_at, started_at
        ) VALUES (?, ?, ?, ?, ?, ?, 'running', ?, ?)
        """,
        (
            job_id,
            thread_id,
            tool_call_id,
            owner,
            tool_name,
            json.dumps(args, ensure_ascii=False),
            stamp,
            stamp,
        ),
    )
    return job_id


def get_job(conn: sqlite3.Connection, job_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM async_tool_jobs WHERE id = ?", (job_id,)
    ).fetchone()


def get_for_thread(
    conn: sqlite3.Connection, job_id: str, thread_id: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM async_tool_jobs WHERE id = ? AND thread_id = ?",
        (job_id, thread_id),
    ).fetchone()


def list_for_thread(conn: sqlite3.Connection, thread_id: str) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM async_tool_jobs WHERE thread_id = ? ORDER BY created_at, rowid",
            (thread_id,),
        ).fetchall()
    )


def list_running(conn: sqlite3.Connection, thread_id: str | None = None) -> list[sqlite3.Row]:
    sql = "SELECT * FROM async_tool_jobs WHERE state = 'running'"
    params: list[Any] = []
    if thread_id is not None:
        sql += " AND thread_id = ?"
        params.append(thread_id)
    sql += " ORDER BY started_at, rowid"
    return list(conn.execute(sql, tuple(params)).fetchall())


def mark_started(
    conn: sqlite3.Connection,
    job_id: str,
    *,
    sandbox: str,
    pid: int,
) -> bool:
    cursor = conn.execute(
        "UPDATE async_tool_jobs SET sandbox = ?, pid = ? WHERE id = ? AND state = 'running'",
        (sandbox, pid, job_id),
    )
    return cursor.rowcount == 1


def finish_job(
    conn: sqlite3.Connection,
    job_id: str,
    *,
    state: str,
    result: dict[str, Any] | None = None,
    error: str | None = None,
    now: str | None = None,
) -> bool:
    fields = ["state = ?", "ended_at = ?"]
    params: list[Any] = [state, now or utcnow_iso()]
    if result is not None:
        fields.append("result_json = ?")
        params.append(json.dumps(result, ensure_ascii=False))
    if error is not None:
        fields.append("error = ?")
        params.append(error)
    params.append(job_id)
    cursor = conn.execute(
        f"UPDATE async_tool_jobs SET {', '.join(fields)} WHERE id = ? AND state = 'running'",
        tuple(params),
    )
    return cursor.rowcount == 1


def mark_running_unknown(
    conn: sqlite3.Connection, thread_id: str, now: str | None = None
) -> list[str]:
    rows = conn.execute(
        "SELECT id FROM async_tool_jobs WHERE thread_id = ? AND state = 'running'",
        (thread_id,),
    ).fetchall()
    ids = [str(row["id"]) for row in rows]
    if ids:
        conn.execute(
            """
            UPDATE async_tool_jobs
            SET state = 'unknown', error = 'job outcome unknown after worker loss',
                ended_at = ?
            WHERE thread_id = ? AND state = 'running'
            """,
            (now or utcnow_iso(), thread_id),
        )
    return ids
