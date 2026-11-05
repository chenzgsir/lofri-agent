from __future__ import annotations

import pytest

from lofri.config import Settings
from lofri.errors import WorkerCrashed, WorkerTimeout
from lofri.runner.supervisor import WorkerSupervisor
from lofri.service.thread_service import ThreadService


def _new_thread(service: ThreadService, settings: Settings) -> str:
    workspace = settings.workspaces_dir / "worker"
    service.ensure_project("worker", workspace)
    return service.create_thread(project_name="worker", title="worker", goal="run in subprocess")


def test_worker_subprocess_completes(service: ThreadService, settings: Settings) -> None:
    thread_id = _new_thread(service, settings)
    supervisor = WorkerSupervisor(
        service,
        thread_id,
        steps=3,
        mode="fake",
        heartbeat_s=1.0,
        timeout_s=15.0,
        lease_ttl_s=15.0,
    )
    assert supervisor.run() == "COMPLETED"

    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "COMPLETED"
    assert row["attempt"] == 1

    events = [event.type for event in service.list_events(thread_id, limit=1000)]
    assert "worker.started" in events
    assert "worker.exited" in events
    assert "thread.completed" in events

    succeeded = sorted(
        {
            int(step["step_no"])
            for step in service.list_steps(thread_id)
            if step["status"] == "succeeded"
        }
    )
    assert succeeded == [1, 2, 3]

    artifact = settings.workspaces_dir / "worker" / "hello.txt"
    assert artifact.exists()
    assert "lofri worker process" in artifact.read_text(encoding="utf-8")


def test_worker_crash_is_recoverable(service: ThreadService, settings: Settings) -> None:
    thread_id = _new_thread(service, settings)
    with pytest.raises(WorkerCrashed) as excinfo:
        WorkerSupervisor(
            service,
            thread_id,
            steps=3,
            mode="fake",
            crash_after=1,
            heartbeat_s=1.0,
            timeout_s=15.0,
            lease_ttl_s=15.0,
        ).run()
    assert excinfo.value.exit_code == 9

    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "RUNNING"
    assert len(service.recover_leases()) == 1

    assert service.recover(force=True) == [thread_id]
    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "PENDING"

    assert (
        WorkerSupervisor(
            service,
            thread_id,
            steps=3,
            mode="fake",
            heartbeat_s=1.0,
            timeout_s=15.0,
            lease_ttl_s=15.0,
        ).run()
        == "COMPLETED"
    )
    steps = service.list_steps(thread_id)
    assert any(step["status"] == "interrupted" for step in steps)
    final = service.get_thread(thread_id)
    assert final is not None
    assert final["attempt"] == 2


def test_worker_hang_is_killed_and_recoverable(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _new_thread(service, settings)
    with pytest.raises(WorkerTimeout):
        WorkerSupervisor(
            service,
            thread_id,
            steps=3,
            mode="fake",
            hang_at=1,
            heartbeat_s=0.2,
            timeout_s=1.0,
            lease_ttl_s=10.0,
        ).run()

    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "RUNNING"
    assert service.recover(force=True) == [thread_id]
    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "PENDING"
