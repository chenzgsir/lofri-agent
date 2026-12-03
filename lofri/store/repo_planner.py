"""SQL repository for persistent goal planning.

The planner service owns transitions; this module only stores and reads rows.
All goal state changes are paired with an append-only ``sa_events`` row by the
caller, in the same transaction.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from lofri.ids import new_id
from lofri.timeutil import utcnow_iso


def create_goal(
    conn: sqlite3.Connection,
    *,
    title: str,
    goal: str,
    source_id: str,
    actor: str,
    project: str,
    max_iterations: int,
    max_items: int,
    now: str | None = None,
) -> str:
    goal_id = new_id("goal")
    stamp = now or utcnow_iso()
    conn.execute(
        "INSERT INTO sa_goals"
        " (id, title, goal, source_id, actor, project, status, iteration,"
        "  max_iterations, max_items, created_at, updated_at, last_progress_at)"
        " VALUES (?, ?, ?, ?, ?, ?, 'active', 1, ?, ?, ?, ?, ?)",
        (
            goal_id,
            title,
            goal,
            source_id,
            actor,
            project,
            max_iterations,
            max_items,
            stamp,
            stamp,
            stamp,
        ),
    )
    return goal_id


def get_goal(conn: sqlite3.Connection, goal_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM sa_goals WHERE id = ?", (goal_id,)).fetchone()


def list_goals(
    conn: sqlite3.Connection, *, status: str | None = None, limit: int = 100
) -> list[sqlite3.Row]:
    if status:
        return list(
            conn.execute(
                "SELECT * FROM sa_goals WHERE status = ?"
                " ORDER BY last_progress_at DESC LIMIT ?",
                (status, limit),
            ).fetchall()
        )
    return list(
        conn.execute(
            "SELECT * FROM sa_goals ORDER BY last_progress_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    )


def update_goal(
    conn: sqlite3.Connection,
    goal_id: str,
    *,
    status: str | None = None,
    iteration: int | None = None,
    last_progress_at: str | None = None,
    now: str | None = None,
) -> None:
    fields: dict[str, Any] = {"updated_at": now or utcnow_iso()}
    if status is not None:
        fields["status"] = status
    if iteration is not None:
        fields["iteration"] = iteration
    if last_progress_at is not None:
        fields["last_progress_at"] = last_progress_at
    assignments = ", ".join(f"{name} = ?" for name in fields)
    conn.execute(
        f"UPDATE sa_goals SET {assignments} WHERE id = ?",
        (*fields.values(), goal_id),
    )


def create_item(
    conn: sqlite3.Connection,
    *,
    goal_id: str,
    iteration: int,
    seq: int,
    title: str,
    detail: str,
    acceptance: str,
    now: str | None = None,
) -> str | None:
    item_id = new_id("goi")
    stamp = now or utcnow_iso()
    cursor = conn.execute(
        "INSERT INTO sa_goal_items"
        " (id, goal_id, iteration, seq, title, detail, acceptance, status,"
        "  evidence, created_at, updated_at)"
        " SELECT ?, ?, ?, ?, ?, ?, ?, 'planned', '', ?, ?"
        " WHERE NOT EXISTS ("
        "   SELECT 1 FROM sa_goal_items"
        "   WHERE goal_id = ? AND iteration = ? AND (title = ? OR seq = ?)"
        " )",
        (
            item_id,
            goal_id,
            iteration,
            seq,
            title,
            detail,
            acceptance,
            stamp,
            stamp,
            goal_id,
            iteration,
            title,
            seq,
        ),
    )
    return item_id if cursor.rowcount == 1 else None


def list_items(
    conn: sqlite3.Connection, *, goal_id: str, iteration: int | None = None
) -> list[sqlite3.Row]:
    if iteration is None:
        return list(
            conn.execute(
                "SELECT * FROM sa_goal_items WHERE goal_id = ? ORDER BY iteration, seq",
                (goal_id,),
            ).fetchall()
        )
    return list(
        conn.execute(
            "SELECT * FROM sa_goal_items WHERE goal_id = ? AND iteration = ?"
            " ORDER BY seq",
            (goal_id, iteration),
        ).fetchall()
    )


def get_item(conn: sqlite3.Connection, item_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sa_goal_items WHERE id = ?", (item_id,)
    ).fetchone()


def get_item_by_ticket(conn: sqlite3.Connection, ticket_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sa_goal_items WHERE ticket_id = ? ORDER BY updated_at DESC LIMIT 1",
        (ticket_id,),
    ).fetchone()


def update_item(
    conn: sqlite3.Connection,
    item_id: str,
    *,
    status: str | None = None,
    ticket_id: str | None = None,
    evidence: str | None = None,
    now: str | None = None,
) -> None:
    fields: dict[str, Any] = {"updated_at": now or utcnow_iso()}
    if status is not None:
        fields["status"] = status
    if ticket_id is not None:
        fields["ticket_id"] = ticket_id
    if evidence is not None:
        fields["evidence"] = evidence
    assignments = ", ".join(f"{name} = ?" for name in fields)
    conn.execute(
        f"UPDATE sa_goal_items SET {assignments} WHERE id = ?",
        (*fields.values(), item_id),
    )
