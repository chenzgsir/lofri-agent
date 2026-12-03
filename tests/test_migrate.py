from __future__ import annotations

import sqlite3

import pytest

from lofri.store import Database, apply_migrations, current_version
from lofri.store.migrate import discover

EXPECTED_TABLES = {
    "async_tool_jobs",
    "approvals",
    "artifacts",
    "events",
    "leases",
    "messages",
    "model_configs",
    "projects",
    "sa_assignments",
    "sa_candidates",
    "sa_effects",
    "sa_evals",
    "sa_goal_items",
    "sa_goals",
    "sa_inputs",
    "sa_main_messages",
    "sa_main_sessions",
    "sa_mandates",
    "sa_reports",
    "sa_route_decisions",
    "sa_sources",
    "sa_subscriptions",
    "sa_threads",
    "sa_tickets",
    "sa_triggers",
    "steps",
    "threads",
    "tool_calls",
    "tools",
    "usage_ledger",
}


def test_migrate_creates_schema(db: Database) -> None:
    assert current_version(db.conn) == 14
    assert {name for name in db.table_names() if not name.startswith("sqlite_")} >= EXPECTED_TABLES


def test_migrate_is_idempotent(db: Database) -> None:
    assert apply_migrations(db) == 14
    assert apply_migrations(db) == 14
    assert current_version(db.conn) == 14


def test_wal_mode_enabled(db: Database) -> None:
    row = db.read_one("PRAGMA journal_mode")
    assert row is not None
    assert str(row[0]).lower() == "wal"


def test_foreign_keys_enabled(db: Database) -> None:
    row = db.read_one("PRAGMA foreign_keys")
    assert row is not None
    assert int(row[0]) == 1


def test_migration_files_are_ordered() -> None:
    numbers = [number for number, _ in discover()]
    assert numbers == sorted(numbers)
    assert numbers[0] == 1


def test_unknown_thread_fk_is_rejected(db: Database) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO steps (id, thread_id, step_no, attempt, phase, status,"
            " idempotency_key, started_at) VALUES ('x','missing',1,1,'llm','running','k','t')"
        )




