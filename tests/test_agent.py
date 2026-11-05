from __future__ import annotations

import pytest

from lofri.config import Settings
from lofri.errors import WorkerCrashed
from lofri.llm.client import ScriptedLLM, default_demo_script
from lofri.runner.supervisor import WorkerSupervisor
from lofri.service.thread_service import ThreadService
from lofri.tools.runtime import ToolError, execute_tool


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
    assert messages[1]["tool_calls"][0]["function"]["name"] == "fs.write"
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
    assert messages[1]["tool_calls"][0]["function"]["name"] == "fs.write"

    assert service.recover(force=True) == [thread_id]
    assert _supervisor(service, thread_id).run() == "COMPLETED"
    assert (settings.workspaces_dir / "agent" / "hello.txt").read_text(
        encoding="utf-8"
    ) == "written by lofri agent\n"
    roles = [message["role"] for message in service.list_messages(thread_id)]
    assert roles.count("tool") == 2


def test_tool_runtime_rejects_path_escape(service: ThreadService, settings: Settings) -> None:
    thread_id = _new_thread(service, settings)
    with pytest.raises(ToolError):
        execute_tool(
            service, thread_id, None, "fs.write", {"path": "../escape.txt", "content": "x"}
        )
    with pytest.raises(ToolError):
        execute_tool(service, thread_id, None, "fs.read", {"path": "../escape.txt"})
