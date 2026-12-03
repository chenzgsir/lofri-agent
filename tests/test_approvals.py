from __future__ import annotations

import json

from typer.testing import CliRunner

from lofri.cli import app
from lofri.config import Settings
from lofri.llm.client import LLMResponse, LLMUsage, ScriptedLLM
from lofri.runner.supervisor import WorkerSupervisor
from lofri.service.thread_service import ThreadService
from lofri.store import repo_approvals, repo_tool_calls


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


def _cli_env(monkeypatch, settings: Settings) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("LOFRI_HOME", str(settings.home))
    monkeypatch.setenv("LOFRI_DB_NAME", settings.db_name)
    monkeypatch.setattr(
        "lofri.cli.build_llm", lambda _settings: ScriptedLLM(_approval_script())
    )


def test_cancel_withdraws_pending_approval(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _new_thread(service, settings)
    assert _supervisor(service, thread_id).run() == "WAITING_APPROVAL"
    approval = service.list_approvals(status="pending")[0]

    assert service.transition(thread_id, "cancel", actor="test") == "CANCELLED"

    assert service.list_approvals(status="pending") == []
    expired = service.get_approval(str(approval["id"]))
    assert expired is not None and expired["status"] == "expired"
    assert expired["reason"] == "thread cancelled"

    calls = repo_tool_calls.list_for_thread(service.db.conn, thread_id)
    parked = [call for call in calls if call["tool_name"] == "shell_exec"]
    assert parked and parked[0]["status"] == "cancelled"

    events = service.list_events(thread_id, limit=500)
    assert any(event.type == "approval.expired" for event in events)


def test_pending_list_hides_legacy_orphan_approvals(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _new_thread(service, settings)
    assert _supervisor(service, thread_id).run() == "WAITING_APPROVAL"
    service.transition(thread_id, "cancel", actor="test")

    # Simulate a stale row written before the withdraw fix existed.
    with service.db.transaction() as conn:
        repo_approvals.create_approval(
            conn, thread_id=thread_id, tool_call_id=None, request={"tool": "shell_exec"}
        )

    assert service.list_approvals(status="pending") == []
    assert len(service.list_approvals(status=None)) == 2


def test_cli_approve_auto_runs_the_thread(
    service: ThreadService, settings: Settings, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    _cli_env(monkeypatch, settings)
    thread_id = _new_thread(service, settings)
    assert _supervisor(service, thread_id).run() == "WAITING_APPROVAL"
    approval = service.list_approvals(status="pending")[0]

    result = CliRunner().invoke(app, ["approve", str(approval["id"])])
    assert result.exit_code == 0, result.output
    assert "PENDING" in result.output
    assert "COMPLETED" in result.output
    assert "next: lofri run" not in result.output
    row = service.get_thread(thread_id)
    assert row is not None and row["status"] == "COMPLETED"
    assert service.list_approvals(status="pending") == []
    tool_messages = [
        message for message in service.list_messages(thread_id) if message["role"] == "tool"
    ]
    assert any("approved-shell" in (message.get("content") or "") for message in tool_messages)


def test_cli_approve_no_auto_run_leaves_thread_pending(
    service: ThreadService, settings: Settings, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    _cli_env(monkeypatch, settings)
    thread_id = _new_thread(service, settings)
    assert _supervisor(service, thread_id).run() == "WAITING_APPROVAL"
    approval = service.list_approvals(status="pending")[0]

    result = CliRunner().invoke(app, ["approve", str(approval["id"]), "--no-auto-run"])
    assert result.exit_code == 0, result.output
    assert f"next: lofri run {thread_id}" in result.output
    row = service.get_thread(thread_id)
    assert row is not None and row["status"] == "PENDING"


def test_cli_reject_auto_runs_the_thread(
    service: ThreadService, settings: Settings, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    _cli_env(monkeypatch, settings)
    thread_id = _new_thread(service, settings)
    assert _supervisor(service, thread_id).run() == "WAITING_APPROVAL"
    approval = service.list_approvals(status="pending")[0]

    result = CliRunner().invoke(
        app, ["approve", str(approval["id"]), "--reject", "--reason", "not allowed"]
    )
    assert result.exit_code == 0, result.output
    assert "COMPLETED" in result.output
    row = service.get_thread(thread_id)
    assert row is not None and row["status"] == "COMPLETED"
    tool_messages = [
        message for message in service.list_messages(thread_id) if message["role"] == "tool"
    ]
    assert any("DENIED" in (message.get("content") or "") for message in tool_messages)
