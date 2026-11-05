"""Lease orchestration (no SQL here; repository owns the statements)."""

from __future__ import annotations

from lofri.store import repo_leases
from lofri.store.db import Database


def acquire(db: Database, thread_id: str, owner: str, ttl_s: float = 30) -> bool:
    with db.transaction() as conn:
        return repo_leases.try_acquire(
            conn,
            resource=repo_leases.thread_resource(thread_id),
            owner=owner,
            ttl_s=ttl_s,
        )


def heartbeat(db: Database, thread_id: str, owner: str, ttl_s: float = 30) -> bool:
    return repo_leases.heartbeat(
        db.conn,
        resource=repo_leases.thread_resource(thread_id),
        owner=owner,
        ttl_s=ttl_s,
    )


def release(db: Database, thread_id: str, owner: str | None = None) -> None:
    with db.transaction() as conn:
        repo_leases.release(conn, repo_leases.thread_resource(thread_id), owner)


def acquire_system_lock(db: Database, owner: str, ttl_s: float = 60) -> bool:
    with db.transaction() as conn:
        return repo_leases.try_acquire(
            conn,
            resource=repo_leases.SYSTEM_LOCK,
            owner=owner,
            ttl_s=ttl_s,
        )


def release_system_lock(db: Database, owner: str | None = None) -> None:
    with db.transaction() as conn:
        repo_leases.release(conn, repo_leases.SYSTEM_LOCK, owner)
