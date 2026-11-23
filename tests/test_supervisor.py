from __future__ import annotations

from contextlib import suppress

import pytest

from lofri.config import Settings
from lofri.errors import WorkerCrashed, WorkerTimeout
from lofri.llm.client import LLMResponse, LLMUsage, ScriptedLLM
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


def test_unavailable_sandbox_fails_thread_without_recovery(
    service: ThreadService, settings: Settings
) -> None:
    """A sandbox that cannot exist is fatal: no RUNNING strand and no held lease."""
    service.ensure_project("closed", settings.workspaces_dir / "closed")
    service.update_project_policy(
        "closed",
        {
            "sandbox": "local",
            "trust_level": "trusted",
            "allowed_commands": ["echo hi"],
        },
    )
    thread_id = service.create_thread(
        project_name="closed", title="closed", goal="run a shell command"
    )
    script = [
        LLMResponse(
            message={
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_shell_closed",
                        "type": "function",
                        "function": {
                            "name": "shell_exec",
                            "arguments": '{"command": "echo hi"}',
                        },
                    }
                ],
            },
            usage=LLMUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
            finish_reason="tool_calls",
            latency_ms=1,
        )
    ]
    supervisor = WorkerSupervisor(
        service,
        thread_id,
        mode="agent",
        max_steps=4,
        heartbeat_s=1.0,
        timeout_s=20.0,
        lease_ttl_s=20.0,
        llm=ScriptedLLM(script),
    )
    assert supervisor.run() == "FAILED"


    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "FAILED"
    assert "local is dev-only" in str(row["error"])
    assert service.recover_leases() == []
    assert service.recover() == []
    assert service.recover(force=True) == []

    events = [event.type for event in service.list_events(thread_id, limit=1000)]
    assert "worker.exited" in events
    assert "thread.failed" in events
    assert "step.interrupted" in events
    assert not [
        step for step in service.list_steps(thread_id) if step["status"] == "running"
    ]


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


class _KilledBeforeReply(WorkerSupervisor):
    """kill -9 between the checkpoint and its reply: the parent writes to a corpse."""

    def _reply(self, request_id: object, **kwargs: object) -> None:
        proc = self._proc
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
            assert proc.stdin is not None
            # Windows accepts small writes into the dead pipe's buffer first,
            # so fill it until the OS actually reports the broken pipe.
            for size in (10, 100, 1_000, 10_000, 100_000, 1_000_000):
                try:
                    proc.stdin.write("x" * size + "\n")
                    proc.stdin.flush()
                except (OSError, ValueError):
                    break
        super()._reply(request_id, **kwargs)  # type: ignore[arg-type]


def test_writing_to_a_dead_worker_reports_a_crash_not_a_pipe_error(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _new_thread(service, settings)
    supervisor = _KilledBeforeReply(
        service,
        thread_id,
        steps=3,
        mode="fake",
        heartbeat_s=0.2,
        timeout_s=20.0,
        lease_ttl_s=20.0,
    )
    with pytest.raises(WorkerCrashed) as excinfo:
        supervisor.run()
    message = str(excinfo.value)
    assert "worker process died" in message
    assert "lofri recover --force" in message
    assert "failed to send to worker" not in message
    assert excinfo.value.exit_code != 0

    row = service.get_thread(thread_id)
    assert row is not None and row["status"] == "RUNNING"
    exits = [
        event
        for event in service.list_events(thread_id, limit=1000)
        if event.type == "worker.exited"
    ]
    assert exits and exits[-1].payload.get("exit_code") == excinfo.value.exit_code

    # The advice in the message must actually work.
    assert service.recover(force=True) == [thread_id]
    assert (
        WorkerSupervisor(
            service,
            thread_id,
            steps=3,
            mode="fake",
            heartbeat_s=1.0,
            timeout_s=20.0,
            lease_ttl_s=20.0,
        ).run()
        == "COMPLETED"
    )


def test_a_closed_worker_stdin_also_reports_a_crash(
    service: ThreadService, settings: Settings
) -> None:
    """`ValueError: I/O operation on closed file` is the same death, another errno."""
    thread_id = _new_thread(service, settings)
    supervisor = WorkerSupervisor(
        service,
        thread_id,
        steps=3,
        mode="fake",
        heartbeat_s=0.2,
        timeout_s=20.0,
        lease_ttl_s=20.0,
    )
    supervisor._spawn()
    try:
        assert supervisor._proc is not None and supervisor._proc.stdin is not None
        supervisor._proc.kill()
        supervisor._proc.wait(timeout=10)
        with suppress(OSError, ValueError):
            supervisor._proc.stdin.close()
        with pytest.raises(WorkerCrashed) as excinfo:
            supervisor._send({"t": "ping"})
        assert "worker process died" in str(excinfo.value)
    finally:
        supervisor._cleanup()
