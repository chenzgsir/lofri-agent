"""Shutdown ordering: a background run thread must never touch a freed handle.

A full-suite run once died with a Windows access violation inside sqlite3: the
run manager reported "not running" while its thread was still writing, and
``Database.close`` freed connections outside the lock every statement holds.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from lofri.config import Settings
from lofri.errors import LofriError
from lofri.llm.client import ScriptedLLM, default_demo_script
from lofri.server.runs import RunManager
from lofri.server.schemas import RunRequest
from lofri.service.thread_service import ThreadService
from lofri.store import Database, apply_migrations


def test_close_refuses_further_work_in_the_closing_thread(tmp_path: Path) -> None:
    db = Database(tmp_path / "closed.db")
    apply_migrations(db)
    db.close()
    with pytest.raises(LofriError, match="database is closed"):
        db.read_one("SELECT 1 AS one")


def test_background_threads_get_a_clear_error_not_a_closed_handle(tmp_path: Path) -> None:
    db = Database(tmp_path / "hammer.db")
    apply_migrations(db)
    stop = threading.Event()
    failures: list[str] = []
    ready = threading.Barrier(5)

    def hammer() -> None:
        try:
            ready.wait(timeout=10)
            while not stop.is_set():
                try:
                    db.read_one("SELECT 1 AS one")
                except LofriError:
                    return
                time.sleep(0.001)
        except BaseException as exc:  # a freed handle shows up here
            failures.append(f"{type(exc).__name__}: {exc}")
        finally:
            db.close_current()

    threads = [threading.Thread(target=hammer, daemon=True) for _ in range(4)]
    for thread in threads:
        thread.start()
    try:
        ready.wait(timeout=10)
        time.sleep(0.05)
        db.close()
        stop.set()
        for thread in threads:
            thread.join(timeout=10)
            assert not thread.is_alive()
    finally:
        stop.set()
    assert failures == []


def test_close_waits_for_an_in_flight_transaction_and_keeps_the_commit(
    tmp_path: Path,
) -> None:
    path = tmp_path / "inflight.db"
    db = Database(path)
    apply_migrations(db)
    service = ThreadService(db, home=tmp_path)
    inside = threading.Event()
    release = threading.Event()
    closed = threading.Event()

    def writer() -> None:
        with db.transaction():
            service.ensure_project("inflight", tmp_path / "ws")
            inside.set()
            release.wait(timeout=10)

    def closer() -> None:
        db.close()
        closed.set()

    writer_thread = threading.Thread(target=writer, daemon=True)
    writer_thread.start()
    assert inside.wait(timeout=10)
    closer_thread = threading.Thread(target=closer, daemon=True)
    closer_thread.start()
    try:
        assert not closed.wait(timeout=0.3), "close ran while a statement was in flight"
    finally:
        release.set()
    writer_thread.join(timeout=10)
    closer_thread.join(timeout=10)
    assert closed.is_set()

    reopened = Database(path)
    try:
        assert ThreadService(reopened, home=tmp_path).get_project_by_name("inflight") is not None
    finally:
        reopened.close()


def test_close_holds_the_statement_lock_while_freeing_handles(tmp_path: Path) -> None:
    """The freed-handle race: close must not release the lock before the last handle."""
    db = Database(tmp_path / "locked.db")
    apply_migrations(db)
    in_loop = threading.Event()
    release = threading.Event()

    class Handle:
        def close(self) -> None:
            in_loop.set()
            release.wait(timeout=10)

    db._connections.append(Handle())  # type: ignore[arg-type]
    closer = threading.Thread(target=db.close, daemon=True)
    closer.start()
    assert in_loop.wait(timeout=10)
    acquired = db._lock.acquire(timeout=0.3)
    if acquired:
        db._lock.release()
    release.set()
    closer.join(timeout=10)
    assert not closer.is_alive()
    assert not acquired, "handles were freed outside the lock every statement holds"


def _run_thread(service: ThreadService, settings: Settings) -> str:
    service.ensure_project("lifecycle", settings.workspaces_dir / "lifecycle")
    return service.create_thread(
        project_name="lifecycle",
        title="lifecycle",
        goal="write hello.txt then finish",
        isolate_workspace=True,
    )


def _manager(service: ThreadService, settings: Settings) -> RunManager:
    return RunManager(
        service,
        settings.model_copy(update={"llm_provider": "scripted"}),
        llm_factory=lambda _settings: ScriptedLLM(default_demo_script()),
    )


def test_wait_covers_the_run_threads_database_work(
    service: ThreadService, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`state != running` is set before the audit writes; wait must cover that too."""
    thread_id = _run_thread(service, settings)
    audit_started = threading.Event()
    audit_finished = threading.Event()
    release = threading.Event()
    real_audit = RunManager._audit_workspace

    def slow_audit(self: RunManager, record: object) -> None:
        audit_started.set()
        release.wait(timeout=20)
        try:
            real_audit(self, record)  # type: ignore[arg-type]
        finally:
            audit_finished.set()

    monkeypatch.setattr(RunManager, "_audit_workspace", slow_audit)
    manager = _manager(service, settings)
    manager.start(thread_id, RunRequest(mode="fake"))
    assert audit_started.wait(timeout=30)
    threading.Timer(0.5, release.set).start()

    record = manager.wait(thread_id, timeout_s=30.0)
    assert record is not None and record.state == "completed"
    assert audit_finished.is_set(), "wait returned while the run thread still used the DB"


def test_run_then_close_repeatedly_stays_clean(
    settings: Settings, tmp_path: Path
) -> None:
    """The original crash shape: settle a run, then tear the database down at once."""
    for index in range(8):
        db = Database(tmp_path / f"cycle-{index}.db")
        apply_migrations(db)
        service = ThreadService(db, home=settings.home)
        thread_id = _run_thread(service, settings)
        manager = _manager(service, settings)
        manager.start(thread_id, RunRequest(mode="fake"))
        record = manager.wait(thread_id, timeout_s=60.0)
        assert record is not None and record.state == "completed", record
        db.close()
        with pytest.raises(LofriError, match="database is closed"):
            db.read_one("SELECT 1 AS one")