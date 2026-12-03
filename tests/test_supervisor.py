from __future__ import annotations

import copy
import threading
import time
from contextlib import suppress
from typing import Any

import pytest

from lofri.config import Settings
from lofri.context import TOOL_RESULT_UNAVAILABLE, sanitize_messages
from lofri.errors import WorkerCrashed, WorkerError, WorkerTimeout
from lofri.llm.client import (
    LLMError,
    LLMResponse,
    LLMTransientError,
    LLMUsage,
    ScriptedLLM,
    default_demo_script,
)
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


class _FailingLLM:
    name = "failing"
    model = "failing-model"

    def __init__(self, error: Exception) -> None:
        self.error = error
        self.calls = 0

    def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> LLMResponse:
        del messages, tools
        self.calls += 1
        raise self.error


def test_transient_llm_failure_suspends_and_resumes_without_crash_budget(
    service: ThreadService,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    thread_id = _new_thread(service, settings)
    llm = _FailingLLM(
        LLMTransientError(
            "temporary timeout",
            cause_type="APITimeoutError",
            attempts=3,
        )
    )
    supervisor = WorkerSupervisor(
        service,
        thread_id,
        mode="agent",
        max_steps=4,
        heartbeat_s=1.0,
        timeout_s=20.0,
        lease_ttl_s=20.0,
        llm=llm,
    )
    original_suspend = service.suspend_transient_llm_failure

    def suspend_after_worker_exit(*args: Any, **kwargs: Any) -> str:
        assert supervisor._proc is not None
        assert supervisor._proc.poll() is not None
        return original_suspend(*args, **kwargs)

    monkeypatch.setattr(service, "suspend_transient_llm_failure", suspend_after_worker_exit)

    assert supervisor.run() == "SUSPENDED"
    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "SUSPENDED"
    assert row["attempt"] == 1
    assert llm.calls == 1
    assert service.recover_leases() == []
    assert service.recover(force=True) == []
    assert [step["status"] for step in service.list_steps(thread_id)] == ["interrupted"]

    events = service.list_events(thread_id, limit=1000)
    assert [event.type for event in events].count("worker.started") == 1
    assert not any(event.type == "scheduler.recovered" for event in events)
    assert not any(event.type == "tool_call.unknown" for event in events)
    error = next(event for event in events if event.type == "llm.error")
    assert error.payload == {
        "model": "failing-model",
        "error_code": "llm_transient_exhausted",
        "retryable": True,
        "status_code": None,
        "cause_type": "APITimeoutError",
        "attempts": 3,
    }
    exited = next(event for event in events if event.type == "worker.exited")
    assert [event.type for event in events].count("worker.exited") == 1
    assert exited.payload["reason"] == "llm_transient_exhausted"
    assert exited.payload["retryable"] is True

    assert service.resume(thread_id) == "PENDING"
    assert (
        WorkerSupervisor(
            service,
            thread_id,
            mode="agent",
            max_steps=4,
            heartbeat_s=1.0,
            timeout_s=20.0,
            lease_ttl_s=20.0,
            llm=ScriptedLLM(default_demo_script()),
        ).run()
        == "COMPLETED"
    )
    final = service.get_thread(thread_id)
    assert final is not None
    assert final["attempt"] == 2
    assert not any(
        event.type == "scheduler.recovered"
        for event in service.list_events(thread_id, limit=1000)
    )


class _WriteThenTransientLLM:
    name = "write-then-transient"
    model = "write-then-transient-model"

    def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> LLMResponse:
        del tools
        assistant_turns = sum(1 for message in messages if message.get("role") == "assistant")
        if assistant_turns == 0:
            return default_demo_script()[0]
        raise LLMTransientError(
            "temporary timeout after tool result",
            cause_type="APITimeoutError",
            attempts=3,
        )


def test_transient_resume_preserves_completed_tool_effects(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _new_thread(service, settings)
    assert (
        WorkerSupervisor(
            service,
            thread_id,
            mode="agent",
            max_steps=4,
            heartbeat_s=1.0,
            timeout_s=20.0,
            lease_ttl_s=20.0,
            llm=_WriteThenTransientLLM(),
        ).run()
        == "SUSPENDED"
    )
    output = settings.workspaces_dir / "worker" / "hello.txt"
    assert output.read_text(encoding="utf-8") == "written by lofri agent\n"
    tool_results = [
        message
        for message in service.list_messages(thread_id)
        if message.get("role") == "tool" and message.get("tool_call_id") == "call_write_demo"
    ]
    assert len(tool_results) == 1

    assert service.resume(thread_id) == "PENDING"
    assert (
        WorkerSupervisor(
            service,
            thread_id,
            mode="agent",
            max_steps=4,
            heartbeat_s=1.0,
            timeout_s=20.0,
            lease_ttl_s=20.0,
            llm=ScriptedLLM(default_demo_script()),
        ).run()
        == "COMPLETED"
    )
    assert output.read_text(encoding="utf-8") == "written by lofri agent\n"
    assert len(service.list_artifacts(thread_id)) == 1
    assert len(
        [
            message
            for message in service.list_messages(thread_id)
            if message.get("role") == "tool"
            and message.get("tool_call_id") == "call_write_demo"
        ]
    ) == 1
    assert not any(
        event.type == "tool_call.unknown"
        for event in service.list_events(thread_id, limit=1000)
    )


def test_repeated_transient_suspensions_do_not_spend_true_crash_budget(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _new_thread(service, settings)
    for _ in range(3):
        assert (
            WorkerSupervisor(
                service,
                thread_id,
                mode="agent",
                max_steps=4,
                heartbeat_s=1.0,
                timeout_s=20.0,
                lease_ttl_s=20.0,
                llm=_FailingLLM(LLMTransientError("temporary", attempts=3)),
            ).run()
            == "SUSPENDED"
        )
        assert service.resume(thread_id) == "PENDING"

    with pytest.raises(WorkerCrashed):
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

    assert service.recover(force=True) == [thread_id]
    recovered = next(
        event
        for event in service.list_events(thread_id, limit=1000)
        if event.type == "scheduler.recovered"
    )
    assert recovered.payload["crash_attempts"] == 1
    assert recovered.payload["attempt"] == 4


def test_non_transient_llm_error_keeps_crash_recovery_semantics(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _new_thread(service, settings)
    with pytest.raises(WorkerError):
        WorkerSupervisor(
            service,
            thread_id,
            mode="agent",
            max_steps=4,
            heartbeat_s=1.0,
            timeout_s=20.0,
            lease_ttl_s=20.0,
            llm=_FailingLLM(LLMError("invalid request")),
        ).run()

    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "RUNNING"
    assert service.recover(force=True) == [thread_id]
    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "PENDING"
    assert not any(
        event.type == "llm.error"
        for event in service.list_events(thread_id, limit=1000)
    )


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


def test_cancel_stops_a_running_worker(service: ThreadService, settings: Settings) -> None:
    thread_id = _new_thread(service, settings)
    supervisor = WorkerSupervisor(
        service,
        thread_id,
        steps=3,
        mode="fake",
        hang_at=1,
        heartbeat_s=0.2,
        timeout_s=30.0,
        lease_ttl_s=10.0,
    )
    result: list[str] = []
    runner = threading.Thread(target=lambda: result.append(supervisor.run()), daemon=True)
    runner.start()

    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        row = service.get_thread(thread_id)
        if row is not None and row["status"] == "RUNNING":
            break
        time.sleep(0.02)

    supervisor.cancel()
    runner.join(timeout=10.0)

    assert not runner.is_alive()
    assert result == ["CANCELLED"]
    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "CANCELLED"
    events = service.list_events(thread_id, limit=200)
    assert any(
        event.type == "worker.exited" and event.payload.get("reason") == "cancelled"
        for event in events
    )
    assert not [
        step for step in service.list_steps(thread_id) if step["status"] == "running"
    ]
    assert service.recover_leases() == []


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


class _RecordingLLM:
    name = "recording"
    model = "recording-model"

    def __init__(self) -> None:
        self.seen_messages: list[list[dict[str, Any]]] = []
        self.calls = 0

    def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> LLMResponse:
        del tools
        self.calls += 1
        self.seen_messages.append(copy.deepcopy(messages))
        return LLMResponse(
            message={"role": "assistant", "content": "done"},
            usage=LLMUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
            finish_reason="stop",
        )


def test_llm_chat_sends_normalized_messages(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _new_thread(service, settings)
    service.append_message(thread_id, role="assistant")
    service.append_message(
        thread_id,
        role="assistant",
        tool_calls=[
            {
                "id": "call_missing",
                "type": "function",
                "function": {"name": "fs_read", "arguments": "{}"},
            }
        ],
    )
    service.append_message(thread_id, role="user", content="continue after compaction")
    service.append_message(
        thread_id, role="tool", tool_call_id="orphan", content="stale result"
    )
    llm = _RecordingLLM()
    supervisor = WorkerSupervisor(service, thread_id, mode="agent", llm=llm)
    assert service.claim(thread_id, supervisor.owner, ttl_s=30.0)
    observed: list[dict[str, Any]] = []

    def check_budget(messages: list[dict[str, Any]]) -> None:
        observed.extend(copy.deepcopy(messages))

    supervisor._check_call_budget = check_budget  # type: ignore[method-assign]

    supervisor._dispatch("llm.chat", {})

    assert llm.calls == 1
    assert len(llm.seen_messages) == 1
    sent = llm.seen_messages[0]
    assert sent == observed
    assert sent[0]["role"] == "system"
    assert {"role": "assistant", "content": None} not in sent
    assert all(message.get("tool_call_id") != "orphan" for message in sent)
    assert {
        "role": "tool",
        "tool_call_id": "call_missing",
        "content": TOOL_RESULT_UNAVAILABLE,
    } in sent
    assert sanitize_messages(sent[1:]) == sent[1:]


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
