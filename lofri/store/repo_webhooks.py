"""Webhook delivery repository: durable idempotency for GitHub deliveries."""

from __future__ import annotations

import sqlite3

from lofri.timeutil import utcnow_iso


def claim(
    conn: sqlite3.Connection,
    *,
    delivery_id: str,
    event: str,
    repo: str | None = None,
    pr_number: int | None = None,
    now: str | None = None,
) -> bool:
    try:
        conn.execute(
            "INSERT INTO webhook_deliveries (delivery_id, event, repo, pr_number, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (delivery_id, event, repo, pr_number, now or utcnow_iso()),
        )
    except sqlite3.IntegrityError:
        return False
    return True


def mark_thread(conn: sqlite3.Connection, delivery_id: str, thread_id: str) -> None:
    conn.execute(
        "UPDATE webhook_deliveries SET thread_id = ? WHERE delivery_id = ?",
        (thread_id, delivery_id),
    )


def release(conn: sqlite3.Connection, delivery_id: str) -> None:
    conn.execute("DELETE FROM webhook_deliveries WHERE delivery_id = ?", (delivery_id,))


def prune(conn: sqlite3.Connection, before_iso: str) -> int:
    cursor = conn.execute(
        "DELETE FROM webhook_deliveries WHERE created_at <= ?", (before_iso,)
    )
    return cursor.rowcount
