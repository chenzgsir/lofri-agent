"""Project repository."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from lofri.ids import new_id
from lofri.timeutil import utcnow_iso


def create_project(
    conn: sqlite3.Connection,
    *,
    name: str,
    workspace_dir: str,
    slug: str | None = None,
    policy: dict[str, Any] | None = None,
    max_parallel: int = 2,
    now: str | None = None,
) -> str:
    project_id = new_id("prj")
    conn.execute(
        "INSERT INTO projects ("
        "id, name, slug, workspace_dir, policy_json, max_parallel, created_at"
        ") VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            project_id,
            name,
            slug or name,
            workspace_dir,
            json.dumps(policy or {}, ensure_ascii=False),
            max_parallel,
            now or utcnow_iso(),
        ),
    )
    return project_id


def get_project(conn: sqlite3.Connection, project_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()


def get_project_by_name(conn: sqlite3.Connection, name: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM projects WHERE name = ?", (name,)).fetchone()


def list_projects(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return list(conn.execute("SELECT * FROM projects ORDER BY created_at").fetchall())


def update_policy(conn: sqlite3.Connection, name: str, policy_json: str) -> bool:
    cursor = conn.execute("UPDATE projects SET policy_json = ? WHERE name = ?", (policy_json, name))
    return cursor.rowcount == 1
