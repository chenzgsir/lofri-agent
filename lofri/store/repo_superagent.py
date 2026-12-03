"""SQL repository for the Superagent domain.

SQL lives only in ``lofri/store`` by project convention. Services pass values
and receive rows; no business transition happens here.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from lofri.ids import new_id
from lofri.timeutil import utcnow_iso


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=False)


def create_source(
    conn: sqlite3.Connection,
    *,
    kind: str,
    name: str,
    config: dict[str, Any] | None = None,
    now: str | None = None,
) -> str:
    source_id = new_id("src")
    conn.execute(
        "INSERT INTO sa_sources (id, kind, name, config_json, read_position, enabled, created_at)"
        " VALUES (?, ?, ?, ?, NULL, 1, ?)",
        (source_id, kind, name, _json(config or {}), now or utcnow_iso()),
    )
    return source_id


def get_source(conn: sqlite3.Connection, source_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM sa_sources WHERE id = ?", (source_id,)).fetchone()


def get_source_by_name(conn: sqlite3.Connection, name: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM sa_sources WHERE name = ?", (name,)).fetchone()


def list_sources(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return list(conn.execute("SELECT * FROM sa_sources ORDER BY created_at").fetchall())


def set_source_position(conn: sqlite3.Connection, source_id: str, position: str) -> None:
    conn.execute(
        "UPDATE sa_sources SET read_position = ? WHERE id = ?", (position, source_id)
    )


def create_thread(
    conn: sqlite3.Connection,
    *,
    source_id: str,
    external_key: str,
    title: str,
    now: str | None = None,
) -> str:
    thread_id = new_id("sat")
    stamp = now or utcnow_iso()
    conn.execute(
        "INSERT INTO sa_threads (id, source_id, external_key, title, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (thread_id, source_id, external_key, title, stamp, stamp),
    )
    return thread_id


def get_thread(conn: sqlite3.Connection, thread_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM sa_threads WHERE id = ?", (thread_id,)).fetchone()


def get_thread_by_external(
    conn: sqlite3.Connection, source_id: str, external_key: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sa_threads WHERE source_id = ? AND external_key = ?",
        (source_id, external_key),
    ).fetchone()


def list_threads(conn: sqlite3.Connection, limit: int = 100) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM sa_threads ORDER BY updated_at DESC LIMIT ?", (limit,)
        ).fetchall()
    )


def touch_thread(conn: sqlite3.Connection, thread_id: str, now: str | None = None) -> None:
    conn.execute(
        "UPDATE sa_threads SET updated_at = ? WHERE id = ?",
        (now or utcnow_iso(), thread_id),
    )


def create_trigger(
    conn: sqlite3.Connection,
    *,
    source_id: str,
    thread_id: str,
    external_id: str,
    kind: str,
    actor: str | None,
    payload: dict[str, Any] | None = None,
    now: str | None = None,
) -> str | None:
    trigger_id = new_id("trg")
    dedupe_key = f"{source_id}:{external_id}"
    try:
        conn.execute(
            "INSERT INTO sa_triggers"
            " (id, source_id, thread_id, external_id, kind, actor, payload_json,"
            "  dedupe_key, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                trigger_id,
                source_id,
                thread_id,
                external_id,
                kind,
                actor,
                _json(payload or {}),
                dedupe_key,
                now or utcnow_iso(),
            ),
        )
    except sqlite3.IntegrityError:
        return None
    position = int(
        conn.execute(
            "SELECT COUNT(*) FROM sa_thread_triggers WHERE thread_id = ?", (thread_id,)
        ).fetchone()[0]
    )
    conn.execute(
        "INSERT INTO sa_thread_triggers (thread_id, trigger_id, position) VALUES (?, ?, ?)",
        (thread_id, trigger_id, position + 1),
    )
    return trigger_id


def get_trigger(conn: sqlite3.Connection, trigger_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM sa_triggers WHERE id = ?", (trigger_id,)).fetchone()


def get_trigger_by_external(
    conn: sqlite3.Connection, source_id: str, external_id: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sa_triggers WHERE source_id = ? AND external_id = ?",
        (source_id, external_id),
    ).fetchone()


def list_triggers(conn: sqlite3.Connection, thread_id: str) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT t.* FROM sa_triggers t"
            " JOIN sa_thread_triggers tt ON tt.trigger_id = t.id"
            " WHERE tt.thread_id = ? ORDER BY tt.position",
            (thread_id,),
        ).fetchall()
    )


def create_policy(
    conn: sqlite3.Connection,
    *,
    mode: str,
    rules: list[dict[str, Any]] | None = None,
    now: str | None = None,
) -> int:
    cursor = conn.execute(
        "INSERT INTO sa_policies (mode, rules_json, created_at) VALUES (?, ?, ?)",
        (mode, _json(rules or []), now or utcnow_iso()),
    )
    return int(cursor.lastrowid or 0)


def get_policy(conn: sqlite3.Connection, version: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sa_policies WHERE version = ?", (version,)
    ).fetchone()


def latest_policy(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sa_policies ORDER BY version DESC LIMIT 1"
    ).fetchone()


def set_source_policy(
    conn: sqlite3.Connection,
    *,
    source_id: str,
    policy_version: int,
    allowed: list[str] | None = None,
    bots: list[str] | None = None,
    admission: dict[str, Any] | None = None,
    now: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO sa_source_policies"
        " (source_id, policy_version, allowed_json, bots_json, admission_json)"
        " VALUES (?, ?, ?, ?, ?)",
        (
            source_id,
            policy_version,
            _json(allowed or []),
            _json(bots or []),
            _json(admission or {}),
        ),
    )


def get_source_policy(
    conn: sqlite3.Connection, source_id: str, policy_version: int
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sa_source_policies WHERE source_id = ? AND policy_version = ?",
        (source_id, policy_version),
    ).fetchone()


def create_eval(
    conn: sqlite3.Connection,
    *,
    thread_id: str,
    policy_version: int,
    state: str = "decided",
    decision: str | None = None,
    strength: str | None = None,
    reason: str = "",
    matched_rules: list[str] | None = None,
    now: str | None = None,
) -> str:
    eval_id = new_id("ev")
    stamp = now or utcnow_iso()
    conn.execute(
        "INSERT INTO sa_evals"
        " (id, thread_id, policy_version, state, decision, strength, reason,"
        "  matched_rules_json, created_at, ended_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            eval_id,
            thread_id,
            policy_version,
            state,
            decision,
            strength,
            reason,
            _json(matched_rules or []),
            stamp,
            stamp,
        ),
    )
    return eval_id


def get_eval(conn: sqlite3.Connection, eval_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM sa_evals WHERE id = ?", (eval_id,)).fetchone()


def list_evals(conn: sqlite3.Connection, thread_id: str) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM sa_evals WHERE thread_id = ? ORDER BY created_at",
            (thread_id,),
        ).fetchall()
    )


def list_all_evals(conn: sqlite3.Connection, limit: int = 100) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM sa_evals ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
    )


def create_decision(
    conn: sqlite3.Connection,
    *,
    trigger_id: str,
    eval_id: str,
    decision: str,
    strength: str | None,
    reason: str = "",
    now: str | None = None,
) -> str:
    decision_id = new_id("dec")
    conn.execute(
        "INSERT INTO sa_decisions"
        " (id, trigger_id, eval_id, decision, strength, reason, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            decision_id,
            trigger_id,
            eval_id,
            decision,
            strength,
            reason,
            now or utcnow_iso(),
        ),
    )
    return decision_id


def create_mandate(
    conn: sqlite3.Connection,
    *,
    policy_version: int,
    scope: dict[str, Any],
    strength: str,
    rules: list[str] | None = None,
    sender: dict[str, Any] | None = None,
    now: str | None = None,
) -> str:
    mandate_id = new_id("man")
    conn.execute(
        "INSERT INTO sa_mandates"
        " (id, policy_version, scope_json, strength, rules_json, sender_json, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            mandate_id,
            policy_version,
            _json(scope),
            strength,
            _json(rules or []),
            _json(sender or {}),
            now or utcnow_iso(),
        ),
    )
    return mandate_id


def get_mandate(conn: sqlite3.Connection, mandate_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM sa_mandates WHERE id = ?", (mandate_id,)).fetchone()


def get_decision_for_trigger(
    conn: sqlite3.Connection, trigger_id: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sa_decisions WHERE trigger_id = ? ORDER BY created_at DESC LIMIT 1",
        (trigger_id,),
    ).fetchone()


def create_ticket(
    conn: sqlite3.Connection,
    *,
    source_id: str,
    mandate_id: str,
    origin_trigger_id: str,
    origin_eval_id: str,
    title: str,
    stage: str,
    now: str | None = None,
) -> str:
    ticket_id = new_id("tkt")
    stamp = now or utcnow_iso()
    conn.execute(
        "INSERT INTO sa_tickets"
        " (id, source_id, mandate_id, origin_trigger_id, origin_eval_id, title,"
        "  state, stage, outcome, created_at, updated_at, ended_at)"
        " VALUES (?, ?, ?, ?, ?, ?, 'open', ?, NULL, ?, ?, NULL)",
        (
            ticket_id,
            source_id,
            mandate_id,
            origin_trigger_id,
            origin_eval_id,
            title,
            stage,
            stamp,
            stamp,
        ),
    )
    return ticket_id


def get_ticket_by_origin_trigger(
    conn: sqlite3.Connection, trigger_id: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sa_tickets WHERE origin_trigger_id = ? ORDER BY created_at LIMIT 1",
        (trigger_id,),
    ).fetchone()


def get_ticket_for_thread(
    conn: sqlite3.Connection, thread_id: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT t.* FROM sa_tickets t"
        " JOIN sa_subscriptions s ON s.ticket_id = t.id"
        " WHERE s.thread_id = ? ORDER BY t.created_at DESC LIMIT 1",
        (thread_id,),
    ).fetchone()


def get_ticket(conn: sqlite3.Connection, ticket_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM sa_tickets WHERE id = ?", (ticket_id,)).fetchone()


def list_tickets(
    conn: sqlite3.Connection,
    *,
    state: str | None = None,
    limit: int = 100,
) -> list[sqlite3.Row]:
    if state:
        return list(
            conn.execute(
                "SELECT * FROM sa_tickets WHERE state = ? ORDER BY updated_at DESC LIMIT ?",
                (state, limit),
            ).fetchall()
        )
    return list(
        conn.execute(
            "SELECT * FROM sa_tickets ORDER BY updated_at DESC LIMIT ?", (limit,)
        ).fetchall()
    )


def update_ticket(
    conn: sqlite3.Connection,
    ticket_id: str,
    *,
    state: str,
    stage: str,
    outcome: str | None,
    ended_at: str | None,
    now: str | None = None,
) -> None:
    conn.execute(
        "UPDATE sa_tickets SET state = ?, stage = ?, outcome = ?, ended_at = ?,"
        " updated_at = ? WHERE id = ?",
        (state, stage, outcome, ended_at, now or utcnow_iso(), ticket_id),
    )


def create_subscription(
    conn: sqlite3.Connection,
    *,
    ticket_id: str,
    thread_id: str,
    context_only: bool = False,
    now: str | None = None,
) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO sa_subscriptions"
        " (ticket_id, thread_id, context_only, created_at) VALUES (?, ?, ?, ?)",
        (ticket_id, thread_id, 1 if context_only else 0, now or utcnow_iso()),
    )


def list_subscriptions(conn: sqlite3.Connection, ticket_id: str) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM sa_subscriptions WHERE ticket_id = ? ORDER BY created_at",
            (ticket_id,),
        ).fetchall()
    )


def has_subscription(conn: sqlite3.Connection, ticket_id: str, thread_id: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sa_subscriptions WHERE ticket_id = ? AND thread_id = ?",
        (ticket_id, thread_id),
    ).fetchone()
    return row is not None


def list_subscriptions_by_thread(
    conn: sqlite3.Connection, thread_id: str
) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM sa_subscriptions WHERE thread_id = ? ORDER BY created_at",
            (thread_id,),
        ).fetchall()
    )


def create_assignment(
    conn: sqlite3.Connection,
    *,
    ticket_id: str,
    executor_thread_id: str | None = None,
    state: str = "pending",
    now: str | None = None,
) -> str:
    assignment_id = new_id("asg")
    conn.execute(
        "INSERT INTO sa_assignments"
        " (id, ticket_id, executor_thread_id, state, created_at, started_at, ended_at)"
        " VALUES (?, ?, ?, ?, ?, NULL, NULL)",
        (assignment_id, ticket_id, executor_thread_id, state, now or utcnow_iso()),
    )
    return assignment_id


def get_assignment(conn: sqlite3.Connection, assignment_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sa_assignments WHERE id = ?", (assignment_id,)
    ).fetchone()


def list_assignments(conn: sqlite3.Connection, ticket_id: str) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM sa_assignments WHERE ticket_id = ? ORDER BY created_at, rowid",
            (ticket_id,),
        ).fetchall()
    )


def list_all_assignments(
    conn: sqlite3.Connection, *, state: str | None = None
) -> list[sqlite3.Row]:
    if state:
        return list(
            conn.execute(
                "SELECT * FROM sa_assignments WHERE state = ? ORDER BY created_at",
                (state,),
            ).fetchall()
        )
    return list(
        conn.execute("SELECT * FROM sa_assignments ORDER BY created_at").fetchall()
    )


def running_assignment(conn: sqlite3.Connection, ticket_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sa_assignments WHERE ticket_id = ? AND state IN ('pending', 'running')"
        " ORDER BY created_at DESC LIMIT 1",
        (ticket_id,),
    ).fetchone()


def get_assignment_by_executor_thread(
    conn: sqlite3.Connection, executor_thread_id: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sa_assignments WHERE executor_thread_id = ?"
        " AND state IN ('pending', 'running') ORDER BY created_at DESC LIMIT 1",
        (executor_thread_id,),
    ).fetchone()


def update_assignment(
    conn: sqlite3.Connection,
    assignment_id: str,
    *,
    state: str,
    executor_thread_id: str | None = None,
    started_at: str | None = None,
    ended_at: str | None = None,
) -> None:
    fields = ["state = ?"]
    params: list[Any] = [state]
    if executor_thread_id is not None:
        fields.append("executor_thread_id = ?")
        params.append(executor_thread_id)
    if started_at is not None:
        fields.append("started_at = ?")
        params.append(started_at)
    if ended_at is not None:
        fields.append("ended_at = ?")
        params.append(ended_at)
    params.append(assignment_id)
    conn.execute(
        f"UPDATE sa_assignments SET {', '.join(fields)} WHERE id = ?", tuple(params)
    )


def create_report(
    conn: sqlite3.Connection,
    *,
    assignment_id: str,
    kind: str,
    summary: str,
    payload: dict[str, Any] | None = None,
    now: str | None = None,
) -> str:
    report_id = new_id("rpt")
    conn.execute(
        "INSERT INTO sa_reports"
        " (id, assignment_id, kind, summary, payload_json, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (
            report_id,
            assignment_id,
            kind,
            summary,
            _json(payload or {}),
            now or utcnow_iso(),
        ),
    )
    return report_id


def list_reports(conn: sqlite3.Connection, assignment_id: str) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM sa_reports WHERE assignment_id = ? ORDER BY created_at, rowid",
            (assignment_id,),
        ).fetchall()
    )


def create_attention(
    conn: sqlite3.Connection,
    *,
    ticket_id: str,
    question: str,
    now: str | None = None,
) -> str:
    attention_id = new_id("att")
    conn.execute(
        "INSERT INTO sa_attentions (id, ticket_id, question, status, created_at)"
        " VALUES (?, ?, ?, 'open', ?)",
        (attention_id, ticket_id, question, now or utcnow_iso()),
    )
    return attention_id


def get_attention(conn: sqlite3.Connection, attention_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sa_attentions WHERE id = ?", (attention_id,)
    ).fetchone()


def list_attentions(
    conn: sqlite3.Connection, ticket_id: str, *, status: str | None = "open"
) -> list[sqlite3.Row]:
    if status:
        return list(
            conn.execute(
                "SELECT * FROM sa_attentions WHERE ticket_id = ? AND status = ?"
                " ORDER BY created_at",
                (ticket_id, status),
            ).fetchall()
        )
    return list(
        conn.execute(
            "SELECT * FROM sa_attentions WHERE ticket_id = ? ORDER BY created_at",
            (ticket_id,),
        ).fetchall()
    )


def list_all_attentions(
    conn: sqlite3.Connection, *, status: str | None = "open"
) -> list[sqlite3.Row]:
    if status:
        return list(
            conn.execute(
                "SELECT * FROM sa_attentions WHERE status = ? ORDER BY created_at",
                (status,),
            ).fetchall()
        )
    return list(
        conn.execute("SELECT * FROM sa_attentions ORDER BY created_at").fetchall()
    )


def answer_attention(
    conn: sqlite3.Connection,
    attention_id: str,
    *,
    answered_by: str,
    answer: str = "",
    now: str | None = None,
) -> bool:
    cursor = conn.execute(
        "UPDATE sa_attentions SET status = 'answered', answered_at = ?, answered_by = ?,"
        " answer = ? WHERE id = ? AND status = 'open'",
        (now or utcnow_iso(), answered_by, answer, attention_id),
    )
    return cursor.rowcount == 1


def create_outbound_message(
    conn: sqlite3.Connection,
    *,
    ticket_id: str,
    payload: dict[str, Any] | None = None,
    channel_id: str | None = None,
    status: str = "pending",
    now: str | None = None,
) -> str:
    message_id = new_id("out")
    conn.execute(
        "INSERT INTO sa_outbound_messages"
        " (id, ticket_id, channel_id, payload_json, status, attempts, created_at, sent_at)"
        " VALUES (?, ?, ?, ?, ?, 0, ?, NULL)",
        (
            message_id,
            ticket_id,
            channel_id,
            json.dumps(payload or {}, ensure_ascii=False),
            status,
            now or utcnow_iso(),
        ),
    )
    return message_id


def get_outbound_message(
    conn: sqlite3.Connection, message_id: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sa_outbound_messages WHERE id = ?", (message_id,)
    ).fetchone()


def mark_outbound_message(
    conn: sqlite3.Connection,
    message_id: str,
    *,
    status: str,
    error: str | None = None,
    now: str | None = None,
) -> None:
    stamp = now or utcnow_iso()
    row = get_outbound_message(conn, message_id)
    payload = json.loads(row["payload_json"]) if row is not None else {}
    if error is not None:
        payload["error"] = error
    conn.execute(
        "UPDATE sa_outbound_messages SET status = ?, attempts = attempts + 1,"
        " payload_json = ?, sent_at = ? WHERE id = ?",
        (
            status,
            json.dumps(payload, ensure_ascii=False),
            stamp if status in {"sent", "dry_run"} else None,
            message_id,
        ),
    )


def list_outbound_messages(
    conn: sqlite3.Connection,
    *,
    ticket_id: str | None = None,
    limit: int = 100,
) -> list[sqlite3.Row]:
    if ticket_id is None:
        return list(
            conn.execute(
                "SELECT * FROM sa_outbound_messages ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        )
    return list(
        conn.execute(
            "SELECT * FROM sa_outbound_messages WHERE ticket_id = ?"
            " ORDER BY created_at DESC LIMIT ?",
            (ticket_id, limit),
        ).fetchall()
    )


def link_pull_request(
    conn: sqlite3.Connection,
    *,
    ticket_id: str,
    repo_name: str,
    number: int,
    html_url: str | None = None,
    state: str = "open",
    merged: bool = False,
    now: str | None = None,
) -> str:
    stamp = now or utcnow_iso()
    existing = get_pull_request(conn, repo_name, number)
    if existing is not None:
        conn.execute(
            "UPDATE sa_pull_requests SET ticket_id = ?, state = ?, html_url = ?,"
            " merged = ?, updated_at = ? WHERE id = ?",
            (
                ticket_id,
                state,
                html_url or existing["html_url"],
                1 if merged else 0,
                stamp,
                str(existing["id"]),
            ),
        )
        return str(existing["id"])
    pr_id = new_id("pr")
    conn.execute(
        "INSERT INTO sa_pull_requests"
        " (id, ticket_id, repo, number, state, html_url, merged, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            pr_id,
            ticket_id,
            repo_name,
            number,
            state,
            html_url,
            1 if merged else 0,
            stamp,
            stamp,
        ),
    )
    return pr_id


def get_pull_request(
    conn: sqlite3.Connection, repo_name: str, number: int
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sa_pull_requests WHERE repo = ? AND number = ?",
        (repo_name, number),
    ).fetchone()


def open_pull_request_for_ticket(
    conn: sqlite3.Connection, ticket_id: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sa_pull_requests WHERE ticket_id = ? AND state = 'open'"
        " ORDER BY created_at LIMIT 1",
        (ticket_id,),
    ).fetchone()


def list_pull_requests(
    conn: sqlite3.Connection, ticket_id: str
) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM sa_pull_requests WHERE ticket_id = ? ORDER BY created_at",
            (ticket_id,),
        ).fetchall()
    )


def list_open_pull_requests(
    conn: sqlite3.Connection, repo_name: str
) -> list[sqlite3.Row]:
    """Only an open PR can still merge or close, so polling skips the rest."""
    return list(
        conn.execute(
            "SELECT * FROM sa_pull_requests WHERE repo = ? AND state = 'open'"
            " ORDER BY number",
            (repo_name,),
        ).fetchall()
    )


def update_pull_request(
    conn: sqlite3.Connection,
    repo_name: str,
    number: int,
    *,
    state: str,
    merged: bool,
    now: str | None = None,
) -> bool:
    cursor = conn.execute(
        "UPDATE sa_pull_requests SET state = ?, merged = ?, updated_at = ?"
        " WHERE repo = ? AND number = ?",
        (state, 1 if merged else 0, now or utcnow_iso(), repo_name, number),
    )
    return cursor.rowcount == 1


def add_event(
    conn: sqlite3.Connection,
    *,
    ticket_id: str | None,
    thread_id: str | None,
    type: str,
    actor: str = "system",
    payload: dict[str, Any] | None = None,
    now: str | None = None,
) -> str:
    event_id = new_id("sae")
    conn.execute(
        "INSERT INTO sa_events (id, ticket_id, thread_id, type, actor, payload_json, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            event_id,
            ticket_id,
            thread_id,
            type,
            actor,
            _json(payload or {}),
            now or utcnow_iso(),
        ),
    )
    return event_id


def list_events(
    conn: sqlite3.Connection, *, ticket_id: str | None = None, limit: int = 200
) -> list[sqlite3.Row]:
    if ticket_id:
        return list(
            conn.execute(
                "SELECT * FROM sa_events WHERE ticket_id = ? ORDER BY created_at LIMIT ?",
                (ticket_id, limit),
            ).fetchall()
        )
    return list(
        conn.execute(
            "SELECT * FROM sa_events ORDER BY created_at LIMIT ?", (limit,)
        ).fetchall()
    )


def latest_goal_event(
    conn: sqlite3.Connection, *, goal_id: str, type: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sa_events WHERE type = ?"
        " AND json_extract(payload_json, '$.goal_id') = ?"
        " ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (type, goal_id),
    ).fetchone()
