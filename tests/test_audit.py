from __future__ import annotations

import sqlite3
from pathlib import Path

from lofri.config import Settings
from lofri.service.thread_service import ThreadService


def test_export_thread_snapshot(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    service.ensure_project("audit", tmp_path / "audit")
    thread_id = service.create_thread(project_name="audit", title="audit", goal="inspect")
    snapshot = service.export_thread_snapshot(thread_id)
    assert snapshot["schema_version"] == 1
    assert snapshot["thread"]["id"] == thread_id
    assert snapshot["thread"]["input"]["goal"] == "inspect"
    assert any(event["type"] == "thread.created" for event in snapshot["events"])
    assert snapshot["messages"][0]["role"] == "user"


def test_sqlite_backup(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    service.ensure_project("backup", tmp_path / "backup")
    service.create_thread(project_name="backup", title="backup", goal="x")
    target = tmp_path / "backup.db"
    service.db.backup_to(target)
    assert target.is_file()
    conn = sqlite3.connect(target)
    try:
        count = conn.execute("SELECT COUNT(*) FROM threads").fetchone()[0]
    finally:
        conn.close()
    assert count == 1
