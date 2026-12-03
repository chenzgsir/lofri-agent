"""Router / Main Session persistence.

SQL stays in the store layer; the Router engine owns transitions.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from lofri.ids import new_id
from lofri.timeutil import utcnow_iso


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def create_main_session(
    conn: sqlite3.Connection,
    *,
    kind: str = "router",
    now: str | None = None,
) -> str:
    session_id = new_id("ms")
    stamp = now or utcnow_iso()
    conn.execute(
        "INSERT INTO sa_main_sessions (id, status, created_at, last_active_at, metadata_json)"
        " VALUES (?, 'idle', ?, ?, ?)",
        (session_id, stamp, stamp, _json({"kind": kind})),
    )
    return session_id


def get_main_session(conn: sqlite3.Connection, session_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sa_main_sessions WHERE id = ?", (session_id,)
    ).fetchone()


def latest_main_session(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sa_main_sessions ORDER BY created_at DESC LIMIT 1"
    ).fetchone()


def main_session_by_kind(conn: sqlite3.Connection, kind: str) -> sqlite3.Row | None:
    row = conn.execute(
        "SELECT * FROM sa_main_sessions WHERE json_extract(metadata_json, '$.kind') = ?"
        " ORDER BY created_at DESC LIMIT 1",
        (kind,),
    ).fetchone()
    if row is None and kind == "router":
        return latest_main_session(conn)
    return row


def ensure_main_session(conn: sqlite3.Connection, *, kind: str) -> sqlite3.Row:
    row = main_session_by_kind(conn, kind)
    if row is None:
        row = get_main_session(conn, create_main_session(conn, kind=kind))
    assert row is not None
    return row


def touch_main_session(
    conn: sqlite3.Connection,
    session_id: str,
    *,
    status: str | None = None,
    now: str | None = None,
) -> None:
    if status is None:
        conn.execute(
            "UPDATE sa_main_sessions SET last_active_at = ? WHERE id = ?",
            (now or utcnow_iso(), session_id),
        )
    else:
        conn.execute(
            "UPDATE sa_main_sessions SET last_active_at = ?, status = ? WHERE id = ?",
            (now or utcnow_iso(), status, session_id),
        )


def append_main_message(
    conn: sqlite3.Connection,
    *,
    session_id: str,
    role: str,
    content: str | None = None,
    payload: dict[str, Any] | None = None,
    now: str | None = None,
) -> str:
    message_id = new_id("msm")
    conn.execute(
        "INSERT INTO sa_main_messages"
        " (id, session_id, role, content, payload_json, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (message_id, session_id, role, content, _json(payload or {}), now or utcnow_iso()),
    )
    return message_id


def list_main_messages(
    conn: sqlite3.Connection,
    session_id: str,
    limit: int = 200,
    *,
    latest: bool = False,
) -> list[sqlite3.Row]:
    if latest:
        return list(
            conn.execute(
                "SELECT id, session_id, role, content, payload_json, created_at FROM ("
                "SELECT *, rowid AS message_order FROM sa_main_messages "
                "WHERE session_id = ? ORDER BY created_at DESC, message_order DESC LIMIT ?"
                ") ORDER BY created_at, message_order",
                (session_id, limit),
            ).fetchall()
        )
    return list(
        conn.execute(
            "SELECT * FROM sa_main_messages WHERE session_id = ?"
            " ORDER BY created_at, rowid LIMIT ?",
            (session_id, limit),
        ).fetchall()
    )


def create_candidate(
    conn: sqlite3.Connection,
    *,
    session_id: str,
    trigger_id: str,
    thread_id: str,
    eval_id: str | None,
    strength: str | None,
    basis: dict[str, Any] | None,
    policy_version: int | None,
    priority: int = 0,
    now: str | None = None,
) -> str | None:
    candidate_id = new_id("cand")
    try:
        conn.execute(
            "INSERT INTO sa_candidates"
            " (id, session_id, trigger_id, thread_id, eval_id, strength,"
            "  basis_json, state, policy_version, priority, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?)",
            (
                candidate_id,
                session_id,
                trigger_id,
                thread_id,
                eval_id,
                strength,
                _json(basis or {}),
                policy_version,
                priority,
                now or utcnow_iso(),
            ),
        )
    except sqlite3.IntegrityError:
        return None
    return candidate_id


def get_candidate(conn: sqlite3.Connection, candidate_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sa_candidates WHERE id = ?", (candidate_id,)
    ).fetchone()


def get_candidate_by_trigger(
    conn: sqlite3.Connection, trigger_id: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sa_candidates WHERE trigger_id = ?", (trigger_id,)
    ).fetchone()


def list_candidates(
    conn: sqlite3.Connection, *, state: str | None = None, limit: int = 100
) -> list[sqlite3.Row]:
    if state:
        return list(
            conn.execute(
                "SELECT * FROM sa_candidates WHERE state = ?"
                " ORDER BY priority DESC, created_at LIMIT ?",
                (state, limit),
            ).fetchall()
        )
    return list(
        conn.execute(
            "SELECT * FROM sa_candidates"
            " ORDER BY priority DESC, created_at LIMIT ?",
            (limit,),
        ).fetchall()
    )


def mark_candidate_delivered(
    conn: sqlite3.Connection,
    candidate_id: str,
    *,
    deadline: str,
    now: str | None = None,
) -> bool:
    cursor = conn.execute(
        "UPDATE sa_candidates SET state = 'delivered', delivered_at = ?, deadline = ?"
        " WHERE id = ? AND state = 'queued'",
        (now or utcnow_iso(), deadline, candidate_id),
    )
    return cursor.rowcount == 1


def mark_candidate_decided(
    conn: sqlite3.Connection, candidate_id: str, *, now: str | None = None
) -> None:
    conn.execute(
        "UPDATE sa_candidates SET state = 'decided', decided_at = ? WHERE id = ?",
        (now or utcnow_iso(), candidate_id),
    )


def mark_candidate_expired(
    conn: sqlite3.Connection, candidate_id: str, *, now: str | None = None
) -> None:
    conn.execute(
        "UPDATE sa_candidates SET state = 'expired', decided_at = ? WHERE id = ?",
        (now or utcnow_iso(), candidate_id),
    )


def requeue_candidate(
    conn: sqlite3.Connection,
    candidate_id: str,
    *,
    basis: dict[str, Any],
    now: str | None = None,
) -> bool:
    """Return a delivered candidate to the queue after a failed Eval."""
    cursor = conn.execute(
        "UPDATE sa_candidates SET state = 'queued', delivered_at = NULL,"
        " deadline = NULL, basis_json = ? WHERE id = ? AND state <> 'decided'",
        (_json(basis), candidate_id),
    )
    return cursor.rowcount == 1


def expire_candidates(conn: sqlite3.Connection, *, now: str) -> list[str]:
    rows = list(
        conn.execute(
            "SELECT id FROM sa_candidates WHERE state = 'delivered'"
            " AND deadline IS NOT NULL AND deadline < ?",
            (now,),
        ).fetchall()
    )
    for row in rows:
        mark_candidate_expired(conn, str(row["id"]), now=now)
    return [str(row["id"]) for row in rows]


def create_route_decision(
    conn: sqlite3.Connection,
    *,
    candidate_id: str,
    trigger_id: str,
    kind: str,
    ticket_id: str | None = None,
    reason: str = "",
    note: str | None = None,
    now: str | None = None,
) -> str:
    decision_id = new_id("rte")
    conn.execute(
        "INSERT INTO sa_route_decisions"
        " (id, candidate_id, trigger_id, kind, ticket_id, reason, note, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            decision_id,
            candidate_id,
            trigger_id,
            kind,
            ticket_id,
            reason,
            note,
            now or utcnow_iso(),
        ),
    )
    return decision_id


def list_route_decisions(
    conn: sqlite3.Connection, *, limit: int = 100
) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM sa_route_decisions ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    )


def get_route_decision_for_candidate(
    conn: sqlite3.Connection, candidate_id: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sa_route_decisions WHERE candidate_id = ?"
        " ORDER BY created_at DESC LIMIT 1",
        (candidate_id,),
    ).fetchone()


def enqueue_effect(
    conn: sqlite3.Connection,
    *,
    kind: str,
    key: str,
    payload: dict[str, Any] | None = None,
    due_at: str | None = None,
    now: str | None = None,
) -> str:
    effect_id = new_id("eff")
    stamp = now or utcnow_iso()
    conn.execute(
        "INSERT INTO sa_effects (id, kind, key, payload_json, state, attempts, due_at, created_at)"
        " VALUES (?, ?, ?, ?, 'pending', 0, ?, ?)"
        " ON CONFLICT(kind, key) DO UPDATE SET payload_json = excluded.payload_json,"
        " state = 'pending', attempts = 0, due_at = excluded.due_at, last_error = NULL",
        (effect_id, kind, key, _json(payload or {}), due_at or stamp, stamp),
    )
    return effect_id


def due_effects(
    conn: sqlite3.Connection, *, now: str, limit: int = 50
) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM sa_effects WHERE state = 'pending' AND due_at <= ?"
            " ORDER BY due_at, created_at LIMIT ?",
            (now, limit),
        ).fetchall()
    )


def get_effect(conn: sqlite3.Connection, effect_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM sa_effects WHERE id = ?", (effect_id,)).fetchone()


def mark_effect(
    conn: sqlite3.Connection,
    effect_id: str,
    *,
    state: str,
    error: str | None = None,
    now: str | None = None,
    due_at: str | None = None,
) -> None:
    conn.execute(
        "UPDATE sa_effects SET state = ?, attempts = attempts + 1, last_error = ?,"
        " due_at = ? WHERE id = ?",
        (state, error, due_at or now or utcnow_iso(), effect_id),
    )


def defer_effect(
    conn: sqlite3.Connection, effect_id: str, *, due_at: str
) -> None:
    """Postpone an effect without consuming a retry attempt."""
    conn.execute(
        "UPDATE sa_effects SET due_at = ? WHERE id = ?", (due_at, effect_id)
    )


def list_effects(
    conn: sqlite3.Connection,
    *,
    state: str | None = None,
    kind: str | None = None,
    limit: int = 200,
) -> list[sqlite3.Row]:
    clauses: list[str] = []
    params: list[Any] = []
    if state is not None:
        clauses.append("state = ?")
        params.append(state)
    if kind is not None:
        clauses.append("kind = ?")
        params.append(kind)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(limit)
    return list(
        conn.execute(
            f"SELECT * FROM sa_effects{where} ORDER BY created_at DESC LIMIT ?",
            tuple(params),
        ).fetchall()
    )


def create_input(
    conn: sqlite3.Connection,
    *,
    ticket_id: str,
    assignment_id: str | None = None,
    trigger_id: str | None = None,
    kind: str = "trigger",
    payload: dict[str, Any] | None = None,
    now: str | None = None,
) -> str:
    input_id = new_id("inp")
    conn.execute(
        "INSERT INTO sa_inputs"
        " (id, ticket_id, assignment_id, trigger_id, kind, payload_json, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            input_id,
            ticket_id,
            assignment_id,
            trigger_id,
            kind,
            _json(payload or {}),
            now or utcnow_iso(),
        ),
    )
    return input_id


def get_input(conn: sqlite3.Connection, input_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM sa_inputs WHERE id = ?", (input_id,)).fetchone()


def list_inputs(conn: sqlite3.Connection, ticket_id: str) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM sa_inputs WHERE ticket_id = ? ORDER BY created_at",
            (ticket_id,),
        ).fetchall()
    )


def mark_input_delivered(
    conn: sqlite3.Connection, input_id: str, *, now: str | None = None
) -> None:
    conn.execute(
        "UPDATE sa_inputs SET delivered_at = ? WHERE id = ? AND delivered_at IS NULL",
        (now or utcnow_iso(), input_id),
    )
