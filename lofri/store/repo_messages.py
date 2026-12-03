"""Message repository: the exact model-visible history (not derived from events)."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from lofri.ids import new_id
from lofri.timeutil import utcnow_iso


def next_seq(conn: sqlite3.Connection, thread_id: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(seq_no), 0) AS n FROM messages WHERE thread_id = ?",
        (thread_id,),
    ).fetchone()
    return int(row["n"]) + 1


def append_message(
    conn: sqlite3.Connection,
    *,
    thread_id: str,
    role: str,
    content: str | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    tool_call_id: str | None = None,
    taint: int = 0,
    tokens: int = 0,
    now: str | None = None,
) -> dict[str, Any]:
    message_id = new_id("msg")
    conn.execute(
        "INSERT INTO messages ("
        "id, thread_id, seq_no, role, content, tool_calls_json, tool_call_id, "
        "taint, tokens, created_at"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            message_id,
            thread_id,
            next_seq(conn, thread_id),
            role,
            content,
            json.dumps(tool_calls, ensure_ascii=False) if tool_calls else None,
            tool_call_id,
            taint,
            tokens,
            now or utcnow_iso(),
        ),
    )
    return {
        "id": message_id,
        "role": role,
        "content": content,
        "tool_calls": tool_calls,
        "tool_call_id": tool_call_id,
    }


def has_tool_result(
    conn: sqlite3.Connection, thread_id: str, tool_call_id: str
) -> bool:
    row = conn.execute(
        "SELECT 1 FROM messages WHERE thread_id = ? AND role = 'tool'"
        " AND tool_call_id = ? LIMIT 1",
        (thread_id, tool_call_id),
    ).fetchone()
    return row is not None


def latest_contents(
    conn: sqlite3.Connection, thread_id: str, *, limit: int = 10
) -> list[str]:
    rows = conn.execute(
        "SELECT content FROM ("
        " SELECT content, seq_no FROM messages"
        " WHERE thread_id = ? AND compacted = 0 AND content IS NOT NULL"
        " ORDER BY seq_no DESC LIMIT ?"
        ") ORDER BY seq_no ASC",
        (thread_id, limit),
    ).fetchall()
    return [str(row["content"]) for row in rows]


def list_messages(
    conn: sqlite3.Connection,
    thread_id: str,
    *,
    include_compacted: bool = False,
    limit: int = 500,
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM messages WHERE thread_id = ?"
    params: list[Any] = [thread_id]
    if not include_compacted:
        sql += " AND compacted = 0"
    sql += " ORDER BY seq_no LIMIT ?"
    params.append(limit)
    messages: list[dict[str, Any]] = []
    for row in conn.execute(sql, tuple(params)).fetchall():
        message: dict[str, Any] = {"role": row["role"], "content": row["content"]}
        if row["tool_calls_json"]:
            try:
                message["tool_calls"] = json.loads(row["tool_calls_json"])
            except json.JSONDecodeError:
                message["tool_calls"] = []
        if row["tool_call_id"]:
            message["tool_call_id"] = row["tool_call_id"]
        messages.append(message)
    return messages
