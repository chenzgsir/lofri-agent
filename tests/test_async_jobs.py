from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from lofri.config import Settings
from lofri.errors import ConflictError, NotFoundError, WorkerCrashed
from lofri.llm.client import LLMResponse, LLMUsage, ScriptedLLM, default_demo_script
from lofri.runner.async_jobs import AsyncJobManager
from lofri.runner.supervisor import WorkerSupervisor
from lofri.sandbox import LocalSandbox
from lofri.service.async_jobs import AsyncJobService
from lofri.service.policy import evaluate
from lofri.service.thread_service import ThreadService
from lofri.store import repo_async_jobs, repo_leases
from lofri.tools.runtime import TOOL_SCHEMAS


def _running_thread(
    service: ThreadService, settings: Settings, name: str = "async"
) -> tuple[str, str]:
    service.ensure_project(name, settings.workspaces_dir / name)
    thread_id = service.create_thread(project_name=name, title=name, goal="async job")
    assert service.claim(thread_id, "owner-a", ttl_s=60)
    return thread_id, "owner-a"


def _script(tmp_path: Path, source: str) -> tuple[Path, str]:
    path = tmp_path / "async_child.py"
    path.write_text(source, encoding="utf-8")
    return path, f'"{sys.executable}" "{path}"'


def _start(
    service: AsyncJobService,
    thread_id: str,
    command: str,
    *,
    owner: str = "owner-a",
) -> dict[str, Any]:
    return service.start(thread_id, {"command": command}, owner=owner)


def test_async_exec_start_preserves_shell_policy_and_schema() -> None:
    schema = next(tool for tool in TOOL_SCHEMAS if tool["function"]["name"] == "async_exec")
    assert set(schema["function"]["parameters"]["properties"]["action"]["enum"]) == {
        "start", "status", "wait", "stop"
    }
    assert evaluate("async_exec", {"action": "start", "command": "rm -rf /"}).kind == "deny"
    assert evaluate("async_exec", {"action": "start", "command": "echo hi"}).kind == "approval"
    policy = {"capabilities": ["fs.read"]}
    assert evaluate("async_exec", {"action": "start", "command": "echo hi"}, policy).kind == "deny"
    assert evaluate("async_exec", {"action": "status", "job_id": "job"}).kind == "allow"
    assert evaluate("async_exec", {"action": "status", "job_id": "job"}, policy).kind == "deny"
    assert evaluate("async_exec", {"action": "invalid"}).kind == "deny"


def test_async_job_start_status_wait_succeeded(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    thread_id, owner = _running_thread(service, settings)
    _, command = _script(tmp_path, "import time\ntime.sleep(0.2)\nprint('finished')\n")
    jobs = AsyncJobService(service.db)
    manager = AsyncJobManager(jobs)
    job = _start(jobs, thread_id, command, owner=owner)
    process = LocalSandbox().start(command, cwd=settings.workspaces_dir / "async")
    manager.start(job, process, timeout_s=5)

    running = manager.status(job["id"], thread_id=thread_id)
    assert running["state"] == "running"
    assert running["pid"] == process.pid
    assert len(manager.wait(job["id"], thread_id=thread_id, timeout_s=1)) >= 1
    finished = manager.wait(job["id"], thread_id=thread_id, timeout_s=5)
    assert finished["state"] == "succeeded"
    assert finished["result"]["ok"] is True
    assert "finished" in finished["result"]["stdout"]
    assert manager.stop(job["id"], thread_id=thread_id, owner=owner)["state"] == "succeeded"
    manager.shutdown()


def test_async_job_stop_is_idempotent(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    thread_id, owner = _running_thread(service, settings)
    _, command = _script(tmp_path, "import time\ntime.sleep(60)\n")
    jobs = AsyncJobService(service.db)
    manager = AsyncJobManager(jobs)
    job = _start(jobs, thread_id, command, owner=owner)
    manager.start(
        job,
        LocalSandbox().start(command, cwd=settings.workspaces_dir / "async"),
        timeout_s=60,
    )
    stopped = manager.stop(job["id"], thread_id=thread_id, owner=owner)
    assert stopped["state"] == "stopped"
    assert stopped["result"].get("stopped") is True, stopped
    assert manager.stop(job["id"], thread_id=thread_id, owner=owner) == stopped
    manager.shutdown()


def test_async_job_timeout_terminates_process(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    thread_id, owner = _running_thread(service, settings)
    _, command = _script(tmp_path, "import time\ntime.sleep(60)\n")
    jobs = AsyncJobService(service.db)
    manager = AsyncJobManager(jobs)
    job = _start(jobs, thread_id, command, owner=owner)
    manager.start(
        job,
        LocalSandbox().start(command, cwd=settings.workspaces_dir / "async"),
        timeout_s=1,
    )
    timed_out = manager.wait(job["id"], thread_id=thread_id, timeout_s=5)
    assert timed_out["state"] == "failed"
    assert "timeout after 1s" in str(timed_out["error"])
    manager.shutdown()


def test_async_jobs_are_isolated_by_thread(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    first, owner = _running_thread(service, settings, "first")
    second, second_owner = _running_thread(service, settings, "second")
    _, command = _script(tmp_path, "import time\ntime.sleep(0.1)\n")
    jobs = AsyncJobService(service.db)
    manager = AsyncJobManager(jobs)
    job = _start(jobs, first, command, owner=owner)
    manager.start(
        job,
        LocalSandbox().start(command, cwd=settings.workspaces_dir / "first"),
        timeout_s=5,
    )
    with pytest.raises(NotFoundError):
        manager.status(job["id"], thread_id=second)
    with pytest.raises(NotFoundError):
        manager.wait(job["id"], thread_id=second, timeout_s=1)
    with pytest.raises(NotFoundError):
        manager.stop(job["id"], thread_id=second, owner=second_owner)
    manager.wait(job["id"], thread_id=first, timeout_s=5)
    manager.shutdown()


def test_async_result_commit_is_lease_fenced(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    thread_id, owner = _running_thread(service, settings)
    _, command = _script(tmp_path, "print('must not commit')\n")
    jobs = AsyncJobService(service.db)
    job = _start(jobs, thread_id, command, owner=owner)
    with service.db.transaction() as conn:
        repo_leases.release(conn, repo_leases.thread_resource(thread_id))
    unknown = jobs.finish(
        job["id"], owner=owner, state="succeeded", result={"ok": True, "stdout": "must not commit"}
    )
    assert unknown["state"] == "unknown"
    assert unknown["result"] is None
    assert jobs.finish(
        job["id"], owner=owner, state="succeeded", result={"ok": True}
    ) == unknown
    calls = service.db.read_all(
        "SELECT status FROM tool_calls WHERE id = ?", (job["tool_call_id"],)
    )
    assert calls[0]["status"] == "unknown"
    with pytest.raises(ConflictError):
        jobs.attach(job["id"], owner="other", sandbox="local", pid=123)


def test_interrupted_jobs_become_unknown_without_replay(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    thread_id, owner = _running_thread(service, settings)
    marker = settings.workspaces_dir / "async" / "effect.txt"
    _, command = _script(
        tmp_path,
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('once')\n"
        "import time\ntime.sleep(60)\n",
    )
    jobs = AsyncJobService(service.db)
    manager = AsyncJobManager(jobs)
    job = _start(jobs, thread_id, command, owner=owner)
    manager.start(
        job,
        LocalSandbox().start(command, cwd=settings.workspaces_dir / "async"),
        timeout_s=60,
    )
    deadline = time.monotonic() + 5
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert marker.read_text(encoding="utf-8") == "once"
    manager.shutdown()
    assert jobs.get(job["id"])["state"] == "unknown"
    assert service.recover(force=True) == [thread_id]
    assert marker.read_text(encoding="utf-8") == "once"
    assert any(event.type == "tool_job.unknown" for event in service.list_events(thread_id))
    assert repo_async_jobs.list_running(service.db.conn) == []


def test_recovery_marks_orphaned_jobs_unknown(
    service: ThreadService, settings: Settings
) -> None:
    thread_id, owner = _running_thread(service, settings)
    jobs = AsyncJobService(service.db)
    job = _start(jobs, thread_id, "echo orphaned", owner=owner)
    with service.db.transaction() as conn:
        repo_leases.try_acquire(
            conn,
            resource=repo_leases.thread_resource(thread_id),
            owner="crashed-owner",
            ttl_s=-1,
        )
    assert service.recover(force=True) == [thread_id]
    assert jobs.get(job["id"])["state"] == "unknown"
    assert any(
        "outcomes are unknown" in message["content"] for message in service.list_messages(thread_id)
    )


def _tool_response(call_id: str, name: str, args: dict[str, Any]) -> LLMResponse:
    return LLMResponse(
        message={
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": call_id,
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args)},
                }
            ],
        },
        usage=LLMUsage(prompt_tokens=20, completion_tokens=12, total_tokens=32),
        finish_reason="tool_calls",
        latency_ms=1,
    )


class _AsyncChainLLM:
    model = "scripted-async"

    def __init__(self, service: ThreadService, thread_id: str, command: str) -> None:
        self.service = service
        self.thread_id = thread_id
        self.command = command
        self.calls = 0

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        del messages, tools
        self.calls += 1
        if self.calls == 1:
            return _tool_response(
                "async-start", "async_exec", {"action": "start", "command": self.command}
            )
        job_id = AsyncJobService(self.service.db).list(self.thread_id)[-1]["id"]
        if self.calls == 2:
            return _tool_response(
                "async-status", "async_exec", {"action": "status", "job_id": job_id}
            )
        if self.calls == 3:
            return _tool_response(
                "async-wait", "async_exec", {"action": "wait", "job_id": job_id, "wait_s": 5}
            )
        return default_demo_script()[1]


def test_worker_async_exec_real_subprocess_chain(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    service.ensure_project("async-worker", settings.workspaces_dir / "async-worker")
    thread_id = service.create_thread(
        project_name="async-worker", title="async worker", goal="run async command"
    )
    marker = settings.workspaces_dir / "async-worker" / "worker-effect.txt"
    _, command = _script(
        tmp_path,
        f"from pathlib import Path\nimport time\nPath({str(marker)!r}).write_text('done')\n"
        "time.sleep(0.3)\nprint('worker-async-ok')\n",
    )
    service.update_project_policy("async-worker", {"allowed_commands": [command]})
    supervisor = WorkerSupervisor(
        service,
        thread_id,
        mode="agent",
        max_steps=8,
        heartbeat_s=1.0,
        timeout_s=20.0,
        lease_ttl_s=20.0,
        llm=_AsyncChainLLM(service, thread_id, command),  # type: ignore[arg-type]
    )
    assert supervisor.run() == "COMPLETED"
    assert marker.read_text(encoding="utf-8") == "done"
    jobs = AsyncJobService(service.db).list(thread_id)
    assert len(jobs) == 1 and jobs[0]["state"] == "succeeded"
    assert "worker-async-ok" in jobs[0]["result"]["stdout"]
    visible = [
        call for call in service.list_tool_calls(thread_id) if call["tool_name"] == "async_exec"
    ]
    internal = [
        call for call in service.list_tool_calls(thread_id) if call["tool_name"] == "shell_exec"
    ]
    assert len(visible) == 3 and len(internal) == 1
    assert all(call["status"] == "succeeded" for call in visible + internal)
    events = [event.type for event in service.list_events(thread_id)]
    assert "tool_job.started" in events and "tool_job.completed" in events
    assert service.list_approvals(status="pending", thread_id=thread_id) == []


def test_worker_crash_after_async_start_does_not_replay_effect(
    service: ThreadService,
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service.ensure_project("async-crash", settings.workspaces_dir / "async-crash")
    thread_id = service.create_thread(
        project_name="async-crash", title="async crash", goal="start then crash"
    )
    marker = settings.workspaces_dir / "async-crash" / "effect.txt"
    _, command = _script(
        tmp_path,
        f"from pathlib import Path\nimport time\nPath({str(marker)!r}).write_text('once')\n"
        "time.sleep(60)\n",
    )
    service.update_project_policy("async-crash", {"allowed_commands": [command]})
    supervisor = WorkerSupervisor(
        service,
        thread_id,
        mode="agent",
        max_steps=8,
        heartbeat_s=1.0,
        timeout_s=20.0,
        lease_ttl_s=20.0,
        llm=_AsyncChainLLM(service, thread_id, command),  # type: ignore[arg-type]
    )
    real_record = service.record_tool_result

    def crash_before_visible_result(*args: Any, **kwargs: Any) -> None:
        name = kwargs.get("tool", args[2] if len(args) > 2 else "")
        if name == "async_exec":
            deadline = time.monotonic() + 5
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            proc = supervisor._proc
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
            raise WorkerCrashed(9, "fault after async start before visible result commit")
        real_record(*args, **kwargs)

    monkeypatch.setattr(service, "record_tool_result", crash_before_visible_result)
    with pytest.raises(WorkerCrashed):
        supervisor.run()
    monkeypatch.setattr(service, "record_tool_result", real_record)
    jobs = AsyncJobService(service.db).list(thread_id)
    assert len(jobs) == 1 and jobs[0]["state"] == "unknown"
    assert marker.read_text(encoding="utf-8") == "once"
    assert service.recover(force=True) == [thread_id]
    resumed = WorkerSupervisor(
        service,
        thread_id,
        mode="agent",
        max_steps=8,
        llm=ScriptedLLM([default_demo_script()[0], default_demo_script()[1]]),
    )
    assert resumed.run() == "COMPLETED"
    assert marker.read_text(encoding="utf-8") == "once"
    assert len(AsyncJobService(service.db).list(thread_id)) == 1


def test_stop_rejects_non_owner(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    thread_id, owner = _running_thread(service, settings)
    _, command = _script(tmp_path, "import time\ntime.sleep(60)\n")
    jobs = AsyncJobService(service.db)
    manager = AsyncJobManager(jobs)
    job = _start(jobs, thread_id, command, owner=owner)
    manager.start(
        job,
        LocalSandbox().start(command, cwd=settings.workspaces_dir / "async"),
        timeout_s=60,
    )
    with pytest.raises(PermissionError):
        manager.stop(job["id"], thread_id=thread_id, owner="other")
    manager.stop(job["id"], thread_id=thread_id, owner=owner)
    manager.shutdown()
