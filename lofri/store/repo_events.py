"""Event repository: append-only, per-thread strictly increasing ``seq``."""

from __future__ import annotations

import sqlite3
from typing import Any

from lofri.events.models import Event, dump_payload
from lofri.ids import new_id
from lofri.store import repo_threads
from lofri.timeutil import utcnow_iso


def append_event(
    conn: sqlite3.Connection,
    *,
    thread_id: str,
    type: str,
    actor: str = "system",
    payload: dict[str, Any] | None = None,
    step_id: str | None = None,
    now: str | None = None,
) -> Event:
    created_at = now or utcnow_iso()
    seq = repo_threads.next_seq(conn, thread_id, created_at)
    event_id = new_id("evt")
    conn.execute(
        """
        INSERT INTO events (
            id, thread_id, seq, type, actor, step_id, payload_json, schema_v, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
        """,
        (event_id, thread_id, seq, type, actor, step_id, dump_payload(payload), created_at),
    )
    return Event(
        id=event_id,
        thread_id=thread_id,
        seq=seq,
        type=type,
        actor=actor,
        step_id=step_id,
        payload=payload or {},
        created_at=created_at,
    )


def list_events(
    conn: sqlite3.Connection,
    *,
    thread_id: str,
    after_seq: int = 0,
    limit: int = 500,
    types: list[str] | None = None,
) -> list[Event]:
    sql = "SELECT * FROM events WHERE thread_id = ? AND seq > ?"
    params: list[Any] = [thread_id, after_seq]
    if types:
        placeholders = ",".join("?" for _ in types)
        sql += f" AND type IN ({placeholders})"
        params.extend(types)
    sql += " ORDER BY seq LIMIT ?"
    params.append(limit)
    return [Event.from_row(row) for row in conn.execute(sql, tuple(params)).fetchall()]


def latest_event(
    conn: sqlite3.Connection, thread_id: str, type: str
) -> Event | None:
    row = conn.execute(
        "SELECT * FROM events WHERE thread_id = ? AND type = ? ORDER BY seq DESC LIMIT 1",
        (thread_id, type),
    ).fetchone()
    return Event.from_row(row) if row is not None else None


def count_events(conn: sqlite3.Connection, thread_id: str) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM events WHERE thread_id = ?", (thread_id,)
    ).fetchone()
    return int(row["n"]) if row else 0


def count_claims_since_run_restart(conn: sqlite3.Connection, thread_id: str) -> int:
    """Normal continuations start a fresh crash budget; total attempts do not."""
    row = conn.execute(
        """
        SELECT COUNT(*) AS n FROM events
        WHERE thread_id = ? AND type = 'scheduler.claimed'
          AND seq > COALESCE((
              SELECT MAX(seq) FROM events
              WHERE thread_id = ? AND type = 'thread.status_changed'
                AND json_extract(payload_json, '$.trigger') IN (
                    'resume', 'iterate', 'approve', 'reject', 'requeue', 'user_message'
                )
          ), 0)
        """,
        (thread_id, thread_id),
    ).fetchone()
    return int(row["n"]) if row else 0
