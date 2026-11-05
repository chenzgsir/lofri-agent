"""Artifact repository."""

from __future__ import annotations

import hashlib
import sqlite3

from lofri.ids import new_id
from lofri.timeutil import utcnow_iso


def insert_artifact(
    conn: sqlite3.Connection,
    *,
    thread_id: str,
    step_id: str | None,
    kind: str,
    name: str,
    rel_path: str | None,
    content: bytes | None = None,
    sha256: str | None = None,
    size_bytes: int | None = None,
    now: str | None = None,
) -> str:
    artifact_id = new_id("art")
    content_bytes = content or b""
    digest = sha256 or hashlib.sha256(content_bytes).hexdigest()
    size = size_bytes if size_bytes is not None else len(content_bytes)
    conn.execute(
        """
        INSERT INTO artifacts (
            id, thread_id, step_id, kind, name, rel_path, sha256, size_bytes, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            artifact_id,
            thread_id,
            step_id,
            kind,
            name,
            rel_path,
            digest,
            size,
            now or utcnow_iso(),
        ),
    )
    return artifact_id


def list_artifacts(conn: sqlite3.Connection, thread_id: str) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM artifacts WHERE thread_id = ? ORDER BY created_at",
            (thread_id,),
        ).fetchall()
    )


def get_artifact(conn: sqlite3.Connection, artifact_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM artifacts WHERE id = ?", (artifact_id,)).fetchone()
