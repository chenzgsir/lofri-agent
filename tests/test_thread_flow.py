from __future__ import annotations

import pytest

from lofri.config import Settings
from lofri.errors import ConflictError, IllegalTransition, NotFoundError
from lofri.events.models import EventType
from lofri.service.thread_service import ThreadService


def _make_thread(service: ThreadService, settings: Settings) -> str:
    service.create_project("demo", settings.workspaces_dir / "demo")
    return service.create_thread(project_name="demo", title="t", goal="g")


def test_thread_lifecycle(service: ThreadService, settings: Settings) -> None:
    thread_id = _make_thread(service, settings)
    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "PENDING"
    assert row["attempt"] == 0

    events = service.list_events(thread_id)
    assert [event.type for event in events] == [EventType.THREAD_CREATED]
    assert events[0].seq == 1

    assert service.claim(thread_id, "worker-1")
    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "RUNNING"
    assert row["attempt"] == 1
    assert row["started_at"]

    step_id, attempt = service.begin_step(thread_id, 1)
    assert step_id.startswith("st_")
    assert attempt == 1
    service.finish_step(thread_id, 1, attempt, output={"ok": True})
    assert service.last_finished_step(thread_id) == 1

    assert service.complete(thread_id, summary="done") == "COMPLETED"
    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "COMPLETED"
    assert row["summary"] == "done"
    assert row["ended_at"]
    assert service.recover_leases() == []

    steps = service.list_steps(thread_id)
    assert [step["step_no"] for step in steps] == [1]
    assert steps[0]["status"] == "succeeded"

    seqs = [event.seq for event in service.list_events(thread_id)]
    assert seqs == list(range(1, len(seqs) + 1))

    with pytest.raises(ConflictError):
        service.claim(thread_id, "worker-2")
    with pytest.raises(IllegalTransition):
        service.transition(thread_id, "cancel")


def test_second_claim_is_rejected_while_running(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _make_thread(service, settings)
    assert service.claim(thread_id, "worker-1")
    with pytest.raises(ConflictError):
        service.claim(thread_id, "worker-2")
    step_id, attempt = service.begin_step(thread_id, 1)
    assert step_id.startswith("st_")
    assert attempt == 1


def test_duplicate_project_rejected(service: ThreadService, settings: Settings) -> None:
    service.create_project("demo", settings.workspaces_dir / "demo")
    other = settings.workspaces_dir / "other"
    with pytest.raises(ConflictError):
        service.create_project("demo", other)
    assert not other.exists()


def test_events_require_existing_thread(service: ThreadService) -> None:
    assert service.get_thread("th_missing") is None
    with pytest.raises(NotFoundError):
        service.begin_step("th_missing", 1)
