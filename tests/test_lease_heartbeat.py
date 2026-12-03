"""Fault injection for lease renewal: a slow model call must not lose the lease."""

from __future__ import annotations

import json
import threading
import time
from typing import Any

import pytest

from lofri.config import Settings
from lofri.errors import LeaseLost
from lofri.llm.client import LLMResponse, LLMUsage, ScriptedLLM
from lofri.runner.supervisor import WorkerSupervisor
from lofri.service.thread_service import ThreadService
from tests.test_budget import _finish_turn, _work_turn


class _BlockingLLM(ScriptedLLM):
    """Stands in for a model endpoint that takes longer than the lease TTL."""

    def __init__(
        self,
        responses: list[LLMResponse],
        service: ThreadService,
        thread_id: str,
        *,
        delay_s: float,
        during_call: Any = None,
    ) -> None:
        super().__init__(responses)
        self.service = service
        self.thread_id = thread_id
        self.delay_s = delay_s
        self.during_call = during_call
        self.sweep_results: list[list[str]] = []

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        if self.calls == 0:
            time.sleep(self.delay_s)
            # The real recovery sweep, run while the parent is stuck in llm.chat.
            self.sweep_results.append(self.service.recover())
            if self.during_call is not None:
                self.during_call()
        return super().chat(messages, tools)


def _thread(service: ThreadService, settings: Settings) -> str:
    service.ensure_project("lease", settings.workspaces_dir / "lease")
    return service.create_thread(
        project_name="lease", title="lease", goal="work slowly then finish"
    )


def test_slow_model_call_does_not_let_recovery_requeue_a_live_worker(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _thread(service, settings)
    llm = _BlockingLLM(
        [_work_turn(0), _finish_turn()],
        service,
        thread_id,
        delay_s=1.5,
    )
    supervisor = WorkerSupervisor(
        service,
        thread_id,
        mode="agent",
        max_steps=6,
        heartbeat_s=0.05,
        timeout_s=30.0,
        lease_ttl_s=0.5,
        llm=llm,
    )
    assert supervisor.run() == "COMPLETED"
    assert llm.sweep_results == [[]]

    row = service.get_thread(thread_id)
    assert row is not None and int(row["attempt"]) == 1
    events = service.list_events(thread_id, limit=1000)
    assert not [event for event in events if event.type == "step.interrupted"]
    assert len([event for event in events if event.type == "worker.started"]) == 1


def test_a_stolen_lease_still_kills_the_worker(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _thread(service, settings)
    llm = _BlockingLLM(
        [_work_turn(0), _finish_turn()],
        service,
        thread_id,
        delay_s=1.0,
        during_call=lambda: service.recover(force=True),
    )
    supervisor = WorkerSupervisor(
        service,
        thread_id,
        mode="agent",
        max_steps=6,
        heartbeat_s=0.05,
        timeout_s=30.0,
        lease_ttl_s=30.0,
        llm=llm,
    )
    with pytest.raises(LeaseLost):
        supervisor.run()
    assert supervisor._proc is not None and supervisor._proc.poll() is not None
    row = service.get_thread(thread_id)
    assert row is not None and row["status"] == "PENDING"
    assert [message["role"] for message in service.list_messages(thread_id)] == ["user"]
    assert service.usage_summary(thread_id)["calls"] == 0
    assert service.list_tool_calls(thread_id) == []


def test_stale_owner_cannot_commit_worker_writes_after_reclaim(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _thread(service, settings)
    old_owner = "owner-old"
    new_owner = "owner-new"
    assert service.claim(thread_id, old_owner, ttl_s=30.0)
    step_id, attempt = service.begin_step(thread_id, 1, owner=old_owner)
    intent = service.begin_tool_call(
        thread_id,
        "call_old",
        "fs_write",
        {"path": "hello.txt", "content": "hello"},
        "write",
        step_id=step_id,
        owner=old_owner,
    )
    assert service.recover(force=True) == [thread_id]
    assert service.claim(thread_id, new_owner, ttl_s=30.0)

    rejected = [
        lambda: service.append_message(
            thread_id, role="assistant", content="stale", owner=old_owner
        ),
        lambda: service.record_usage(
            thread_id,
            step_id,
            model="scripted-demo",
            prompt_tokens=10,
            completion_tokens=5,
            total_tokens=15,
            owner=old_owner,
        ),
        lambda: service.record_tool_result(
            thread_id,
            "call_old",
            "fs_write",
            {"path": "hello.txt", "content": "hello"},
            "write",
            {"ok": True},
            call_row_id=str(intent["id"]),
            owner=old_owner,
        ),
        lambda: service.finish_step(thread_id, 1, attempt, owner=old_owner),
        lambda: service.begin_step(thread_id, 2, owner=old_owner),
        lambda: service.write_artifact(
            thread_id, step_id, "stale.txt", "stale", owner=old_owner
        ),
        lambda: service.complete(thread_id, summary="stale", owner=old_owner),
        lambda: service.append_event(
            thread_id, "worker.started", actor="supervisor", owner=old_owner
        ),
    ]
    for commit in rejected:
        with pytest.raises(LeaseLost):
            commit()

    row = service.get_thread(thread_id)
    assert row is not None and row["status"] == "RUNNING"
    assert [message["role"] for message in service.list_messages(thread_id)] == [
        "user",
        "tool",
    ]
    assert service.usage_summary(thread_id)["calls"] == 0
    calls = service.list_tool_calls(thread_id)
    assert len(calls) == 1 and calls[0]["status"] == "unknown"
    assert not (settings.workspaces_dir / "lease" / "stale.txt").exists()
    assert len(service.list_steps(thread_id)) == 1

    service.append_message(
        thread_id, role="assistant", content="current", owner=new_owner
    )
    service.record_usage(
        thread_id,
        None,
        model="scripted-demo",
        prompt_tokens=10,
        completion_tokens=5,
        total_tokens=15,
        owner=new_owner,
    )
    assert service.complete(thread_id, summary="done", owner=new_owner) == "COMPLETED"
    assert service.usage_summary(thread_id)["calls"] == 1


def test_renewal_after_a_clean_finish_is_not_a_lease_loss(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _thread(service, settings)
    supervisor = WorkerSupervisor(
        service,
        thread_id,
        mode="agent",
        max_steps=6,
        heartbeat_s=0.05,
        timeout_s=30.0,
        lease_ttl_s=30.0,
        llm=ScriptedLLM([_finish_turn()]),
    )
    assert supervisor.run() == "COMPLETED"
    # Completing releases the lease; a tick that lands afterwards must stay quiet.
    supervisor._renew_lease()


def test_heartbeat_thread_stops_with_the_run(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _thread(service, settings)
    supervisor = WorkerSupervisor(
        service,
        thread_id,
        mode="fake",
        steps=3,
        heartbeat_s=0.05,
        timeout_s=30.0,
        lease_ttl_s=30.0,
    )
    assert supervisor.run() == "COMPLETED"
    assert supervisor._heartbeat_thread is None
    assert supervisor._heartbeat_stop.is_set()


def _slow_shell_turn(command: str) -> LLMResponse:
    return LLMResponse(
        message={
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_slow_shell",
                    "type": "function",
                    "function": {
                        "name": "shell_exec",
                        "arguments": json.dumps({"command": command}),
                    },
                }
            ],
        },
        usage=LLMUsage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
        finish_reason="tool_calls",
        latency_ms=1,
    )


def test_slow_tool_survives_a_concurrent_recovery_sweep(
    service: ThreadService, settings: Settings
) -> None:
    """Tool execution blocks the same dispatch path as llm.chat, with a real sandbox."""
    thread_id = _thread(service, settings)
    service.update_project_policy("lease", {"allowed_commands": ["python -m timeit"]})
    command = 'python -m timeit -n 1 -r 1 -s "import time" "time.sleep(2)"'
    supervisor = WorkerSupervisor(
        service,
        thread_id,
        mode="agent",
        max_steps=6,
        heartbeat_s=0.05,
        timeout_s=60.0,
        lease_ttl_s=0.5,
        llm=ScriptedLLM([_slow_shell_turn(command), _finish_turn()]),
    )

    sweeps: list[list[str]] = []
    stop = threading.Event()

    def sweep() -> None:
        try:
            while not stop.wait(0.05):
                sweeps.append(service.recover())
        finally:
            service.db.close_current()

    watcher = threading.Thread(target=sweep, daemon=True)
    watcher.start()
    started = time.monotonic()
    try:
        assert supervisor.run() == "COMPLETED"
    finally:
        stop.set()
        watcher.join(timeout=5.0)
    elapsed = time.monotonic() - started

    assert elapsed >= 2.0, "the blocking tool did not actually run"
    assert sweeps and all(result == [] for result in sweeps)
    row = service.get_thread(thread_id)
    assert row is not None and int(row["attempt"]) == 1