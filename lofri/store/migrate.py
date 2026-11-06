"""Forward-only SQLite migrations tracked via ``PRAGMA user_version``."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from lofri.store.db import Database

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_FILE_RE = re.compile(r"^(\d{4})_.+\.sql$")


def discover(migrations_dir: Path | None = None) -> list[tuple[int, Path]]:
    directory = migrations_dir or MIGRATIONS_DIR
    found: list[tuple[int, Path]] = []
    for path in sorted(directory.glob("*.sql")):
        match = _FILE_RE.match(path.name)
        if not match:
            raise RuntimeError(f"migration file must be NNNN_name.sql: {path.name}")
        found.append((int(match.group(1)), path))
    numbers = [number for number, _ in found]
    if len(numbers) != len(set(numbers)):
        raise RuntimeError(f"duplicate migration numbers: {numbers}")
    return found


def current_version(conn: sqlite3.Connection) -> int:
    row = conn.execute("PRAGMA user_version").fetchone()
    return int(row[0])


def latest_version(migrations_dir: Path | None = None) -> int:
    found = discover(migrations_dir)
    return found[-1][0] if found else 0


def split_statements(sql: str) -> list[str]:
    """Split a SQL script into complete statements without using executescript."""
    statements: list[str] = []
    buffer = ""
    for line in sql.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            statement = buffer.strip()
            if statement:
                statements.append(statement)
            buffer = ""
    if buffer.strip():
        raise RuntimeError("unterminated SQL statement in migration script")
    return statements


def apply_migrations(db: Database, migrations_dir: Path | None = None) -> int:
    """Apply pending migrations in order; each file runs in its own transaction."""
    version = current_version(db.conn)
    for number, path in discover(migrations_dir):
        if number <= version:
            continue
        statements = split_statements(path.read_text(encoding="utf-8"))
        with db.transaction() as conn:
            for statement in statements:
                conn.execute(statement)
            conn.execute(f"PRAGMA user_version = {number}")
        version = number
    return version
