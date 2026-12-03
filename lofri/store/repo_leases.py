"""Lease repository: the only uniqueness primitive for "this thread has a live worker"."""

from __future__ import annotations

import sqlite3

from lofri.timeutil import iso_after, utcnow_iso

SYSTEM_LOCK = "system:server"


def thread_resource(thread_id: str) -> str:
    return f"thread:{thread_id}"


def get_lease(conn: sqlite3.Connection, resource: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM leases WHERE resource = ?", (resource,)).fetchone()


def try_acquire(
    conn: sqlite3.Connection,
    *,
    resource: str,
    owner: str,
    ttl_s: float,
    run_id: str | None = None,
    pid: int | None = None,
    now: str | None = None,
) -> bool:
    now = now or utcnow_iso()
    expires_at = iso_after(ttl_s)
    existing = get_lease(conn, resource)
    if existing is not None and existing["owner_epoch"] != owner and existing["expires_at"] > now:
        return False
    conn.execute(
        """
        INSERT INTO leases (
            resource, owner_epoch, owner_pid, run_id, acquired_at, heartbeat_at, expires_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(resource) DO UPDATE SET
            owner_epoch = excluded.owner_epoch,
            owner_pid = excluded.owner_pid,
            run_id = excluded.run_id,
            acquired_at = excluded.acquired_at,
            heartbeat_at = excluded.heartbeat_at,
            expires_at = excluded.expires_at
        """,
        (resource, owner, pid, run_id, now, now, expires_at),
    )
    return True


def owned(
    conn: sqlite3.Connection,
    *,
    resource: str,
    owner: str,
    now: str | None = None,
) -> bool:
    lease = get_lease(conn, resource)
    return bool(
        lease is not None
        and lease["owner_epoch"] == owner
        and lease["expires_at"] > (now or utcnow_iso())
    )


def heartbeat(
    conn: sqlite3.Connection,
    *,
    resource: str,
    owner: str,
    ttl_s: float,
) -> bool:
    now = utcnow_iso()
    cursor = conn.execute(
        "UPDATE leases SET heartbeat_at = ?, expires_at = ? WHERE resource = ? AND owner_epoch = ?",
        (now, iso_after(ttl_s), resource, owner),
    )
    return cursor.rowcount == 1


def release(conn: sqlite3.Connection, resource: str, owner: str | None = None) -> None:
    if owner is None:
        conn.execute("DELETE FROM leases WHERE resource = ?", (resource,))
    else:
        conn.execute("DELETE FROM leases WHERE resource = ? AND owner_epoch = ?", (resource, owner))


def expired(
    conn: sqlite3.Connection,
    *,
    now: str | None = None,
    include_all: bool = False,
) -> list[sqlite3.Row]:
    now = now or utcnow_iso()
    if include_all:
        return list(
            conn.execute(
                "SELECT * FROM leases WHERE resource <> ? ORDER BY expires_at",
                (SYSTEM_LOCK,),
            ).fetchall()
        )
    return list(
        conn.execute(
            "SELECT * FROM leases WHERE expires_at < ? ORDER BY expires_at",
            (now,),
        ).fetchall()
    )


def list_leases(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return list(conn.execute("SELECT * FROM leases ORDER BY resource").fetchall())
