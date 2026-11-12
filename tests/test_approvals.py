from __future__ import annotations

import json

from lofri.config import Settings
from lofri.llm.client import LLMResponse, LLMUsage, ScriptedLLM
from lofri.runner.supervisor import WorkerSupervisor
from lofri.service.thread_service import ThreadService


def _approval_script() -> list[LLMResponse]:
    return [
        LLMResponse(
            message={
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_shell_1",
                        "type": "function",
                        "function": {
                            "name": "shell_exec",
                            "arguments": json.dumps({"command": "echo approved-shell"}),
                        },
                    }
                ],
            },
            usage=LLMUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
        ),
        LLMResponse(
            message={
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_finish_1",
                        "type": "function",
                        "function": {
                            "name": "finish",
                            "arguments": json.dumps({"summary": "approval flow done"}),
                        },
                    }
                ],
            },
            usage=LLMUsage(prompt_tokens=20, completion_tokens=5, total_tokens=25),
        ),
    ]


def _new_thread(service: ThreadService, settings: Settings) -> str:
    service.ensure_project("approval", settings.workspaces_dir / "approval")
    return service.create_thread(
        project_name="approval",
        title="approval task",
        goal="run a shell command then finish",
    )


def _supervisor(service: ThreadService, thread_id: str) -> WorkerSupervisor:
    return WorkerSupervisor(
        service,
        thread_id,
        mode="agent",
        max_steps=8,
        heartbeat_s=1.0,
        timeout_s=20.0,
        lease_ttl_s=20.0,
        llm=ScriptedLLM(_approval_script()),
    )


def test_shell_call_parks_until_approved(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _new_thread(service, settings)
    assert _supervisor(service, thread_id).run() == "WAITING_APPROVAL"

    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "WAITING_APPROVAL"
    assert service.recover_leases() == []

    approvals = service.list_approvals(status="pending")
    assert len(approvals) == 1
    approval = approvals[0]
    request = json.loads(approval["request_json"])
    assert request["tool"] == "shell_exec"

    result = service.decide_approval(
        str(approval["id"]), decision="approve", reviewer="test"
    )
    assert result["thread_status"] == "PENDING"

    assert _supervisor(service, thread_id).run() == "COMPLETED"
    messages = service.list_messages(thread_id)
    tool_messages = [message for message in messages if message["role"] == "tool"]
    assert any("approved-shell" in (message.get("content") or "") for message in tool_messages)


def test_safe_read_only_shell_is_auto_approved(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _new_thread(service, settings)
    responses = _approval_script()
    responses[0].message["tool_calls"][0]["function"] = {
        "name": "shell_exec",
        "arguments": json.dumps({"command": "od -c /dev/null"}),
    }
    supervisor = WorkerSupervisor(
        service,
        thread_id,
        mode="agent",
        max_steps=8,
        heartbeat_s=1.0,
        timeout_s=20.0,
        lease_ttl_s=20.0,
        llm=ScriptedLLM(responses),
    )
    assert supervisor.run() == "COMPLETED"
    assert service.list_approvals(status="pending") == []


def test_reject_call_returns_denial_to_model(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _new_thread(service, settings)
    assert _supervisor(service, thread_id).run() == "WAITING_APPROVAL"
    approval = service.list_approvals(status="pending")[0]
    service.decide_approval(
        str(approval["id"]), decision="reject", reviewer="test", reason="not allowed"
    )

    assert _supervisor(service, thread_id).run() == "COMPLETED"
    messages = service.list_messages(thread_id)
    tool_messages = [message for message in messages if message["role"] == "tool"]
    assert any("DENIED" in (message.get("content") or "") for message in tool_messages)


def test_denied_by_policy_does_not_park(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _new_thread(service, settings)
    responses = _approval_script()
    responses[0].message["tool_calls"][0]["function"] = {
        "name": "shell_exec",
        "arguments": json.dumps({"command": "rm -rf /"}),
    }
    supervisor = WorkerSupervisor(
        service,
        thread_id,
        mode="agent",
        max_steps=8,
        heartbeat_s=1.0,
        timeout_s=20.0,
        lease_ttl_s=20.0,
        llm=ScriptedLLM(responses),
    )
    assert supervisor.run() == "COMPLETED"
    assert service.list_approvals(status="pending") == []
    messages = service.list_messages(thread_id)
    assert any("deny-list" in (message.get("content") or "") for message in messages)
