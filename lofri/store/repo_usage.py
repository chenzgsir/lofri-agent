"""Usage ledger: per-call token/cost accounting."""

from __future__ import annotations

import sqlite3

from lofri.timeutil import utcnow_iso


def record_usage(
    conn: sqlite3.Connection,
    *,
    thread_id: str,
    project_id: str,
    step_id: str | None,
    purpose: str,
    prompt_tokens: int,
    completion_tokens: int,
    cached_tokens: int = 0,
    usd: float = 0.0,
    latency_ms: int | None = None,
    now: str | None = None,
) -> int:
    cursor = conn.execute(
        """
        INSERT INTO usage_ledger (
            thread_id, project_id, step_id, purpose,
            prompt_tokens, completion_tokens, cached_tokens, usd, latency_ms, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            thread_id,
            project_id,
            step_id,
            purpose,
            prompt_tokens,
            completion_tokens,
            cached_tokens,
            usd,
            latency_ms,
            now or utcnow_iso(),
        ),
    )
    conn.execute(
        "UPDATE threads SET used_tokens = used_tokens + ?, used_usd = used_usd + ?"
        " WHERE id = ?",
        (prompt_tokens + completion_tokens, usd, thread_id),
    )
    return int(cursor.lastrowid or 0)
