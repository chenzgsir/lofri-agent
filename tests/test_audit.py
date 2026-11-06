from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

from typer.testing import CliRunner

from lofri.cli import app as cli_app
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


def test_audit_export_csv(
    settings: Settings, service: ThreadService, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("LOFRI_HOME", str(settings.home))
    monkeypatch.setenv("LOFRI_DB_NAME", settings.db_name)
    service.ensure_project("csv", tmp_path / "csv-workspace")
    thread_id = service.create_thread(
        project_name="csv", title="=SUM(A1)", goal="inspect"
    )
    output = tmp_path / "audit.csv"
    result = CliRunner().invoke(
        cli_app, ["audit", "export", "-o", str(output), "--format", "csv"]
    )
    assert result.exit_code == 0, result.output

    with output.open(encoding="utf-8", newline="") as handle:
        header = next(csv.reader(handle))
    assert header == [
        "thread_id",
        "project_id",
        "project_name",
        "title",
        "status",
        "attempt",
        "created_at",
        "ended_at",
        "used_tokens",
        "used_usd",
        "event_count",
        "tool_call_count",
        "artifact_count",
        "approval_count",
    ]
    with output.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 1
    assert rows[0]["thread_id"] == thread_id
    assert rows[0]["status"] == "PENDING"
    assert rows[0]["title"] == "'=SUM(A1)"
    assert int(rows[0]["event_count"]) >= 1
    assert int(rows[0]["tool_call_count"]) == 0
    assert int(rows[0]["artifact_count"]) == 0
    assert int(rows[0]["approval_count"]) == 0

    bad = CliRunner().invoke(
        cli_app, ["audit", "export", "-o", str(output), "--format", "xml"]
    )
    assert bad.exit_code == 2
