from __future__ import annotations

import threading

from lofri.config import Settings
from lofri.service.thread_service import ThreadService
from lofri.store import Database


def test_concurrent_threads_share_one_database_safely(
    service: ThreadService, settings: Settings
) -> None:
    """Regression: one shared connection raised InterfaceError under parallel runs."""
    service.ensure_project("conc", settings.workspaces_dir / "conc")
    thread_ids = [
        service.create_thread(project_name="conc", title=f"t{index}", goal="write hello.txt")
        for index in range(8)
    ]
    failures: dict[str, str] = {}
    barrier = threading.Barrier(len(thread_ids))

    def work(thread_id: str) -> None:
        try:
            barrier.wait(timeout=10)
            for _ in range(60):
                assert service.get_thread(thread_id) is not None
                service.append_event(thread_id, "step.started", actor="test", payload={"n": 1})
            assert service.claim(thread_id, f"owner-{thread_id}", ttl_s=30.0)
            service.complete(thread_id, summary="done")
        except BaseException as exc:
            failures[thread_id] = f"{type(exc).__name__}: {exc}"

    workers = [
        threading.Thread(target=work, args=(thread_id,), daemon=True)
        for thread_id in thread_ids
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=60)
        assert not worker.is_alive()
    assert failures == {}

    for thread_id in thread_ids:
        row = service.get_thread(thread_id)
        assert row is not None
        assert row["status"] == "COMPLETED"
        assert row["attempt"] == 1
        events = service.list_events(thread_id, limit=1000)
        seqs = [event.seq for event in events]
        assert seqs == list(range(1, len(events) + 1)), "event log has gaps or duplicates"
        counts: dict[str, int] = {}
        for event in events:
            counts[event.type] = counts.get(event.type, 0) + 1
        assert counts["thread.created"] == 1
        assert counts["step.started"] == 60
        assert counts["scheduler.claimed"] == 1
        assert counts["thread.completed"] == 1


def test_close_current_releases_only_the_calling_connection(
    db: Database, service: ThreadService, settings: Settings
) -> None:
    service.ensure_project("conc", settings.workspaces_dir / "conc")
    thread_id = service.create_thread(project_name="conc", title="t", goal="g")
    main_conn = db.conn
    seen: list[bool] = []

    def work() -> None:
        seen.append(db.conn is not main_conn)
        assert service.get_thread(thread_id) is not None
        db.close_current()
        seen.append(db.conn is not main_conn)
        db.close_current()

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    worker.join(timeout=30)
    assert not worker.is_alive()
    assert seen == [True, True]
    assert db.conn is main_conn
    assert service.get_thread(thread_id) is not None