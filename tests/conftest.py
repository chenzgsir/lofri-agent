from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from lofri.config import Settings, get_settings
from lofri.service.thread_service import ThreadService
from lofri.store import Database, apply_migrations


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> Iterator[None]:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    return Settings(home=tmp_path / "home", db_name="test.db", _env_file=None)  # type: ignore[call-arg]


@pytest.fixture()
def db(settings: Settings) -> Iterator[Database]:
    settings.ensure_dirs()
    database = Database(settings.db_path)
    apply_migrations(database)
    try:
        yield database
    finally:
        database.close()


@pytest.fixture()
def service(db: Database, settings: Settings) -> ThreadService:
    return ThreadService(db, home=settings.home)
