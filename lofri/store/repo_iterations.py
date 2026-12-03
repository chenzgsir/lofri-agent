"""SQL for per-thread iteration rules. Only this module touches the tables."""

from __future__ import annotations

import sqlite3
from typing import Any

from lofri.timeutil import utcnow_iso


def get_rule(conn: sqlite3.Connection, thread_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM thread_iterations WHERE thread_id = ?", (thread_id,)
    ).fetchone()


def list_rules(conn: sqlite3.Connection, *, limit: int = 100) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT r.*, t.status AS thread_status, t.title AS thread_title"
            " FROM thread_iterations r JOIN threads t ON t.id = r.thread_id"
            " ORDER BY r.updated_at DESC LIMIT ?",
            (limit,),
        )
    )


def list_active(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT r.thread_id, r.statuses, t.status AS current_status"
            " FROM thread_iterations r"
            " JOIN threads t ON t.id = r.thread_id"
            " WHERE r.state = 'active' ORDER BY t.updated_at ASC"
        )
    )


def create_rule(
    conn: sqlite3.Connection,
    *,
    thread_id: str,
    max_iterations: int,
    statuses: str,
    budget_increment_tokens: int,
    budget_increment_usd: float,
    max_steps_increment: int,
    max_cumulative_tokens: int,
    max_cumulative_usd: float,
    convergence_markers: str,
    max_consecutive_failures: int,
    now: str | None = None,
) -> None:
    at = now or utcnow_iso()
    conn.execute(
        "INSERT INTO thread_iterations ("
        " thread_id, state, statuses, max_iterations, budget_increment_tokens,"
        " budget_increment_usd, max_steps_increment, max_cumulative_tokens,"
        " max_cumulative_usd, convergence_markers, max_consecutive_failures,"
        " created_at, updated_at) VALUES (?, 'active', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(thread_id) DO UPDATE SET"
        " state='active', statuses=excluded.statuses,"
        " max_iterations=excluded.max_iterations,"
        " budget_increment_tokens=excluded.budget_increment_tokens,"
        " budget_increment_usd=excluded.budget_increment_usd,"
        " max_steps_increment=excluded.max_steps_increment,"
        " max_cumulative_tokens=excluded.max_cumulative_tokens,"
        " max_cumulative_usd=excluded.max_cumulative_usd,"
        " convergence_markers=excluded.convergence_markers,"
        " max_consecutive_failures=excluded.max_consecutive_failures,"
        " stop_reason='', updated_at=excluded.updated_at",
        (
            thread_id,
            statuses,
            max_iterations,
            budget_increment_tokens,
            budget_increment_usd,
            max_steps_increment,
            max_cumulative_tokens,
            max_cumulative_usd,
            convergence_markers,
            max_consecutive_failures,
            at,
            at,
        ),
    )


def update_rule(conn: sqlite3.Connection, thread_id: str, **fields: Any) -> bool:
    if not fields:
        return False
    assignments = ", ".join(f"{name} = ?" for name in fields)
    values = list(fields.values())
    values.extend([thread_id])
    cursor = conn.execute(
        f"UPDATE thread_iterations SET {assignments} WHERE thread_id = ?", tuple(values)
    )
    return cursor.rowcount == 1


def set_state(
    conn: sqlite3.Connection,
    thread_id: str,
    *,
    state: str,
    stop_reason: str = "",
    now: str | None = None,
) -> bool:
    return update_rule(
        conn,
        thread_id,
        state=state,
        stop_reason=stop_reason,
        updated_at=now or utcnow_iso(),
    )


def record_success(
    conn: sqlite3.Connection,
    thread_id: str,
    *,
    iteration: int,
    cumulative_tokens: int,
    cumulative_usd: float,
    last_step_no: int,
    last_status: str,
    now: str | None = None,
) -> bool:
    at = now or utcnow_iso()
    return update_rule(
        conn,
        thread_id,
        iteration=iteration,
        cumulative_tokens=cumulative_tokens,
        cumulative_usd=cumulative_usd,
        last_step_no=last_step_no,
        last_status=last_status,
        consecutive_failures=0,
        last_iteration_at=at,
        updated_at=at,
    )


def record_failure(
    conn: sqlite3.Connection,
    thread_id: str,
    *,
    consecutive_failures: int,
    stop_reason: str,
    pause: bool,
    now: str | None = None,
) -> bool:
    fields: dict[str, Any] = {
        "consecutive_failures": consecutive_failures,
        "stop_reason": stop_reason,
        "updated_at": now or utcnow_iso(),
    }
    if pause:
        fields["state"] = "paused"
    return update_rule(conn, thread_id, **fields)
