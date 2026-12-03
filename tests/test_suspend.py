from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from lofri.config import Settings
from lofri.errors import LeaseLost
from lofri.llm.client import LLMResponse, LLMUsage, ScriptedLLM
from lofri.runner.supervisor import WorkerSupervisor
from lofri.service.thread_service import ThreadService
from lofri.store import Database, repo_events, repo_leases


def test_max_steps_suspends_instead_of_failing(
    service: ThreadService, settings: Settings, tmp_path: Path
) -> None:
    service.ensure_project("suspend", settings.workspaces_dir / "suspend")
    thread_id = service.create_thread(
        project_name="suspend", title="budget", goal="write one file then continue"
    )
    llm = ScriptedLLM(
        [
            LLMResponse(
                message={
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_write",
                            "type": "function",
                            "function": {
                                "name": "fs_write",
                                "arguments": json.dumps(
                                    {"path": "partial.txt", "content": "partial"}
                                ),
                            },
                        }
                    ],
                },
                usage=LLMUsage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
            )
        ]
    )
    supervisor = WorkerSupervisor(
        service,
        thread_id,
        mode="agent",
        max_steps=2,
        heartbeat_s=1.0,
        timeout_s=20.0,
        lease_ttl_s=20.0,
        llm=llm,
    )
    assert supervisor.run() == "SUSPENDED"
    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "SUSPENDED"
    artifacts = service.list_artifacts(thread_id)
    assert artifacts and artifacts[0]["rel_path"] == "partial.txt"


def _new_running_thread(service: ThreadService, settings: Settings) -> str:
    service.ensure_project("transient", settings.workspaces_dir / "transient")
    thread_id = service.create_thread(
        project_name="transient", title="transient", goal="retry after model failure"
    )
    assert service.claim(thread_id, "owner-1")
    service.begin_step(thread_id, 1)
    return thread_id


def test_transient_suspension_rolls_back_all_state_on_event_failure(
    service: ThreadService,
    settings: Settings,
    db: Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    thread_id = _new_running_thread(service, settings)
    original = repo_events.append_event

    def fail_worker_exit(conn: Any, **kwargs: Any) -> Any:
        if kwargs.get("type") == "worker.exited":
            raise RuntimeError("injected event write failure")
        return original(conn, **kwargs)

    monkeypatch.setattr(repo_events, "append_event", fail_worker_exit)
    with pytest.raises(RuntimeError, match="injected event write failure"):
        service.suspend_transient_llm_failure(
            thread_id,
            owner="owner-1",
            reason="temporary model failure",
            event_payload={"retryable": True, "cause_type": "APITimeoutError"},
            exit_code=-9,
        )

    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "RUNNING"
    assert [step["status"] for step in service.list_steps(thread_id)] == ["running"]
    lease = repo_leases.get_lease(db.conn, repo_leases.thread_resource(thread_id))
    assert lease is not None
    assert lease["owner_epoch"] == "owner-1"
    event_types = [event.type for event in service.list_events(thread_id, limit=1000)]
    assert "llm.error" not in event_types
    assert "worker.exited" not in event_types
    assert "step.interrupted" not in event_types
    assert "thread.suspended" not in event_types


def test_transient_suspension_refuses_a_stolen_lease(
    service: ThreadService,
    settings: Settings,
    db: Database,
) -> None:
    thread_id = _new_running_thread(service, settings)
    with db.transaction() as conn:
        resource = repo_leases.thread_resource(thread_id)
        repo_leases.release(conn, resource)
        assert repo_leases.try_acquire(
            conn, resource=resource, owner="owner-2", ttl_s=30.0
        )

    with pytest.raises(LeaseLost):
        service.suspend_transient_llm_failure(
            thread_id,
            owner="owner-1",
            reason="temporary model failure",
            event_payload={"retryable": True},
            exit_code=-9,
        )

    row = service.get_thread(thread_id)
    assert row is not None
    assert row["status"] == "RUNNING"
    assert [step["status"] for step in service.list_steps(thread_id)] == ["running"]
    lease = repo_leases.get_lease(db.conn, repo_leases.thread_resource(thread_id))
    assert lease is not None
    assert lease["owner_epoch"] == "owner-2"
