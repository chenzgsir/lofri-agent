from __future__ import annotations

import pytest

from lofri.config import Settings
from lofri.errors import SimulatedCrash
from lofri.runner.fake import ARTIFACT_NAME, FakeRunner
from lofri.service.thread_service import ThreadService
from lofri.store import Database


def _new_thread(service: ThreadService, settings: Settings) -> str:
    workspace = settings.workspaces_dir / "recovery"
    service.ensure_project("recovery", workspace)
    return service.create_thread(project_name="recovery", title="crash", goal="crash and resume")


def test_crash_then_recover_then_resume(
    service: ThreadService, settings: Settings, db: Database
) -> None:
    thread_id = _new_thread(service, settings)

    with pytest.raises(SimulatedCrash):
        FakeRunner(service, thread_id).run(steps=3, crash_after=1)

    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "RUNNING"
    assert row["attempt"] == 1
    assert len(service.recover_leases()) == 1

    recovered = service.recover(force=True)
    assert recovered == [thread_id]

    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "PENDING"
    assert service.recover_leases() == []
    interrupted = [
        step for step in service.list_steps(thread_id) if step["status"] == "interrupted"
    ]
    assert [step["step_no"] for step in interrupted] == [1]

    assert service.recover(force=True) == []

    status = FakeRunner(service, thread_id).run(steps=3)
    assert status == "COMPLETED"

    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "COMPLETED"
    assert row["attempt"] == 2

    steps = service.list_steps(thread_id)
    succeeded = sorted({int(step["step_no"]) for step in steps if step["status"] == "succeeded"})
    assert succeeded == [1, 2, 3]
    assert any(step["status"] == "interrupted" for step in steps)

    artifact = settings.workspaces_dir / "recovery" / ARTIFACT_NAME
    assert artifact.exists()
    assert "lofri" in artifact.read_text(encoding="utf-8")

    seqs = [event.seq for event in service.list_events(thread_id, limit=1000)]
    assert seqs == list(range(1, len(seqs) + 1))


def test_running_tool_call_becomes_unknown_on_recovery(
    service: ThreadService, settings: Settings, db: Database
) -> None:
    thread_id = _new_thread(service, settings)
    assert service.claim(thread_id, "worker-1")
    step_id, _ = service.begin_step(thread_id, 1, phase="tool")
    db.execute(
        "INSERT INTO tool_calls (id, thread_id, step_id, tool_name, args_json, status,"
        " risk, dedupe_key, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (
            "tc_test",
            thread_id,
            step_id,
            "shell.exec",
            "{}",
            "running",
            "exec",
            "k",
            "2026-01-01T00:00:00.000Z",
        ),
    )

    recovered = service.recover(force=True)
    assert recovered == [thread_id]
    row = db.read_one("SELECT status FROM tool_calls WHERE id = 'tc_test'")
    assert row is not None
    assert row["status"] == "unknown"


def test_recovery_respects_attempt_limit(
    service: ThreadService, settings: Settings, db: Database
) -> None:
    thread_id = _new_thread(service, settings)
    for attempt in range(1, 4):
        assert service.claim(thread_id, f"worker-{attempt}")
        service.recover(force=True)
    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "FAILED"
    assert "exhausted" in str(row["error"])


def test_normal_continuations_do_not_consume_crash_attempts(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _new_thread(service, settings)
    for cycle in range(5):
        assert service.claim(thread_id, f"cycle-{cycle}")
        service.suspend(thread_id, "budget exhausted")
        assert service.resume(thread_id) == "PENDING"

    assert service.claim(thread_id, "crashed-worker")
    assert service.recover(force=True) == [thread_id]
    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "PENDING"
    assert row["attempt"] == 6
    recovered = [
        event
        for event in service.list_events(thread_id, limit=1000)
        if event.type == "scheduler.recovered"
    ]
    assert recovered[-1].payload["attempt"] == 6
    assert recovered[-1].payload["crash_attempts"] == 1
