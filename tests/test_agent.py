from __future__ import annotations

import pytest

from lofri.config import Settings
from lofri.errors import WorkerCrashed
from lofri.llm.client import LLMResponse, LLMUsage, ScriptedLLM, default_demo_script
from lofri.runner import supervisor as supervisor_module
from lofri.runner.supervisor import SYSTEM_PROMPT, WorkerSupervisor
from lofri.service.thread_service import ThreadService
from lofri.tools.runtime import TOOL_SCHEMAS, ToolError, execute_tool


def test_agent_guidance_requires_grounded_finish_and_documents_windows_shell() -> None:
    assert "Never claim a command or check passed" in SYSTEM_PROMPT
    assert "actual tool result confirms success" in SYSTEM_PROMPT
    assert "explicitly identify the root causes and changed files" in SYSTEM_PROMPT
    assert "shell_exec uses cmd.exe" in SYSTEM_PROMPT
    assert "do not use POSIX heredocs" in SYSTEM_PROMPT
    shell_schema = next(
        tool["function"] for tool in TOOL_SCHEMAS if tool["function"]["name"] == "shell_exec"
    )
    assert "cmd.exe on Windows" in shell_schema["description"]
    assert "may run without approval" in shell_schema["description"]


def _invalid_regex_script() -> list[LLMResponse]:
    responses = [
        LLMResponse(
            message={
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": call_id,
                        "type": "function",
                        "function": {
                            "name": "fs_search",
                            "arguments": f'{{"pattern": "{pattern}"}}',
                        },
                    }
                ],
            },
            usage=LLMUsage(prompt_tokens=20, completion_tokens=12, total_tokens=32),
            finish_reason="tool_calls",
            latency_ms=1,
        )
        for call_id, pattern in (
            ("call_invalid_regex", "a(b"),
            ("call_valid_regex", "def main"),
        )
    ]
    responses.append(default_demo_script()[1])
    return responses


def _new_thread(service: ThreadService, settings: Settings) -> str:
    workspace = settings.workspaces_dir / "agent"
    service.ensure_project("agent", workspace)
    return service.create_thread(
        project_name="agent",
        title="agent task",
        goal="write hello.txt, then finish",
    )


def _supervisor(service: ThreadService, thread_id: str, **kwargs: object) -> WorkerSupervisor:
    options: dict[str, object] = {
        "mode": "agent",
        "max_steps": 8,
        "heartbeat_s": 1.0,
        "timeout_s": 20.0,
        "lease_ttl_s": 20.0,
        "llm": ScriptedLLM(default_demo_script()),
    }
    options.update(kwargs)
    return WorkerSupervisor(service, thread_id, **options)  # type: ignore[arg-type]


def test_agent_loop_writes_artifact_and_completes(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _new_thread(service, settings)
    assert _supervisor(service, thread_id).run() == "COMPLETED"

    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "COMPLETED"
    assert row["used_tokens"] == 82  # 32 + 50 from the scripted turns

    artifact = settings.workspaces_dir / "agent" / "hello.txt"
    assert artifact.exists()
    assert artifact.read_text(encoding="utf-8") == "written by lofri agent\n"

    messages = service.list_messages(thread_id)
    assert [message["role"] for message in messages] == [
        "user",
        "assistant",
        "tool",
        "assistant",
        "tool",
    ]
    assert messages[1]["tool_calls"][0]["function"]["name"] == "fs_write"
    assert messages[3]["tool_calls"][0]["function"]["name"] == "finish"
    assert messages[2]["tool_call_id"] == "call_write_demo"

    usage_rows = service.db.read_all(
        "SELECT prompt_tokens, completion_tokens FROM usage_ledger WHERE thread_id = ?",
        (thread_id,),
    )
    assert len(usage_rows) == 2
    events = [event.type for event in service.list_events(thread_id, limit=1000)]
    assert "llm.request" in events
    assert "llm.usage" in events
    assert "tool_call.result" in events


def test_agent_crash_during_llm_step_resumes(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _new_thread(service, settings)
    with pytest.raises(WorkerCrashed) as excinfo:
        _supervisor(service, thread_id, crash_after=1).run()
    assert excinfo.value.exit_code == 9

    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "RUNNING"
    assert service.recover(force=True) == [thread_id]

    assert _supervisor(service, thread_id).run() == "COMPLETED"
    final = service.get_thread(thread_id)
    assert final is not None
    assert final["status"] == "COMPLETED"
    assert final["attempt"] == 2
    assert (settings.workspaces_dir / "agent" / "hello.txt").exists()


def test_agent_crash_after_tool_call_executes_pending_call_on_resume(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _new_thread(service, settings)
    with pytest.raises(WorkerCrashed):
        _supervisor(service, thread_id, crash_after=2).run()

    # The assistant tool-call message is persisted; no tool result yet.
    messages = service.list_messages(thread_id)
    assert [message["role"] for message in messages] == ["user", "assistant"]
    assert messages[1]["tool_calls"][0]["function"]["name"] == "fs_write"

    assert service.recover(force=True) == [thread_id]
    assert _supervisor(service, thread_id).run() == "COMPLETED"
    assert (settings.workspaces_dir / "agent" / "hello.txt").read_text(
        encoding="utf-8"
    ) == "written by lofri agent\n"
    roles = [message["role"] for message in service.list_messages(thread_id)]
    assert roles.count("tool") == 2


def test_tool_effect_before_result_commit_is_unknown_and_not_replayed(
    service: ThreadService, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread_id = _new_thread(service, settings)
    writes = 0
    real_execute = supervisor_module.execute_tool

    def counted_execute(
        service_arg: ThreadService,
        thread_id_arg: str,
        step_id: str | None,
        name: str,
        args: dict[str, object],
        *,
        owner: str | None = None,
    ) -> dict[str, object]:
        nonlocal writes
        result = real_execute(
            service_arg,
            thread_id_arg,
            step_id,
            name,
            args,
            owner=owner,
        )  # type: ignore[arg-type]
        if name == "fs_write" and result.get("ok"):
            writes += 1
        return result

    monkeypatch.setattr(supervisor_module, "execute_tool", counted_execute)
    first = _supervisor(service, thread_id)
    real_record = service.record_tool_result

    def crash_after_effect(*args: object, **kwargs: object) -> None:
        assert writes == 1
        assert (settings.workspaces_dir / "agent" / "hello.txt").exists()
        calls = service.list_tool_calls(thread_id)
        assert len(calls) == 1 and calls[0]["status"] == "running"
        proc = first._proc
        assert proc is not None and proc.poll() is None
        proc.kill()
        proc.wait(timeout=10)
        raise WorkerCrashed(9, "fault after side effect before result commit")

    monkeypatch.setattr(service, "record_tool_result", crash_after_effect)
    with pytest.raises(WorkerCrashed):
        first.run()
    monkeypatch.setattr(service, "record_tool_result", real_record)

    assert service.recover(force=True) == [thread_id]
    calls = service.list_tool_calls(thread_id)
    assert len(calls) == 1 and calls[0]["status"] == "unknown"
    synthetic = [
        message
        for message in service.list_messages(thread_id)
        if message.get("tool_call_id") == "call_write_demo"
    ]
    assert len(synthetic) == 1
    assert "side effect is unknown" in str(synthetic[0]["content"])

    assert _supervisor(
        service, thread_id, llm=ScriptedLLM(default_demo_script())
    ).run() == "COMPLETED"
    assert writes == 1
    assert service.get_thread(thread_id)["status"] == "COMPLETED"  # type: ignore[index]


def test_invalid_regex_is_returned_to_agent_for_correction(
    service: ThreadService, settings: Settings
) -> None:
    workspace = settings.workspaces_dir / "agent"
    workspace.mkdir(parents=True)
    (workspace / "app.py").write_text("def main():\n    return 1\n", encoding="utf-8")
    thread_id = _new_thread(service, settings)

    assert _supervisor(service, thread_id, llm=ScriptedLLM(_invalid_regex_script())).run() == (
        "COMPLETED"
    )

    row = service.get_thread(thread_id)
    assert row is not None and row["status"] == "COMPLETED"
    assert row["attempt"] == 1
    messages = service.list_messages(thread_id)
    assert [message["role"] for message in messages] == [
        "user",
        "assistant",
        "tool",
        "assistant",
        "tool",
        "assistant",
        "tool",
    ]
    assert "invalid regex" in str(messages[2]["content"])
    assert "missing )" in str(messages[2]["content"])
    assert "app.py" in str(messages[4]["content"])
    assert [step["status"] for step in service.list_steps(thread_id)] == ["succeeded"] * 6

    calls = service.list_tool_calls(thread_id)
    assert len(calls) == 3
    assert '"ok": false' in str(calls[0]["result_json"])
    assert all(call["status"] == "succeeded" for call in calls)
    assert service.list_approvals(status="pending", thread_id=thread_id) == []
    exits = [
        event
        for event in service.list_events(thread_id, limit=1000)
        if event.type == "worker.exited"
    ]
    assert exits[-1].payload["exit_code"] == 0


class _KilledAfterInvalidRegexCheckpoint(WorkerSupervisor):
    def _reply(self, request_id: object, **kwargs: object) -> None:
        result = kwargs.get("result")
        if isinstance(result, dict):
            tool_result = result.get("result")
            if isinstance(tool_result, dict) and "invalid regex" in str(
                tool_result.get("error", "")
            ):
                proc = self._proc
                if proc is not None and proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=10)
        super()._reply(request_id, **kwargs)  # type: ignore[arg-type]


def test_invalid_regex_checkpoint_is_not_replayed_after_crash(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _new_thread(service, settings)
    with pytest.raises(WorkerCrashed):
        _KilledAfterInvalidRegexCheckpoint(
            service,
            thread_id,
            mode="agent",
            max_steps=8,
            heartbeat_s=0.2,
            timeout_s=20.0,
            lease_ttl_s=20.0,
            llm=ScriptedLLM(_invalid_regex_script()),
        ).run()

    messages = service.list_messages(thread_id)
    assert [message["role"] for message in messages] == ["user", "assistant", "tool"]
    assert "invalid regex" in str(messages[-1]["content"])
    row = service.get_thread(thread_id)
    assert row is not None and row["status"] == "RUNNING"

    assert service.recover(force=True) == [thread_id]
    assert _supervisor(service, thread_id, llm=ScriptedLLM(_invalid_regex_script())).run() == (
        "COMPLETED"
    )

    row = service.get_thread(thread_id)
    assert row is not None and row["status"] == "COMPLETED"
    assert row["attempt"] == 2
    messages = service.list_messages(thread_id)
    assert sum("invalid regex" in str(message["content"] or "") for message in messages) == 1
    calls = service.list_tool_calls(thread_id)
    assert len(calls) == 3
    assert sum("a(b" in str(call["args_json"]) for call in calls) == 1
    assert all(call["status"] != "unknown" for call in calls)


def test_tool_runtime_rejects_path_escape(service: ThreadService, settings: Settings) -> None:
    thread_id = _new_thread(service, settings)
    with pytest.raises(ToolError):
        execute_tool(
            service, thread_id, None, "fs_write", {"path": "../escape.txt", "content": "x"}
        )
    with pytest.raises(ToolError):
        execute_tool(service, thread_id, None, "fs_read", {"path": "../escape.txt"})
