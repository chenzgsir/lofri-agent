from __future__ import annotations

import hashlib
import hmac
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lofri.config import Settings
from lofri.errors import ConflictError
from lofri.llm.client import LLMResponse, ScriptedLLM, default_demo_script
from lofri.server.app import create_app
from lofri.service.thread_service import ThreadService
from lofri.store import Database, apply_migrations
from lofri.tools.runtime import execute_tool


@pytest.fixture()
def api(tmp_path: Path) -> tuple[TestClient, Settings, ThreadService]:
    settings = Settings(
        home=tmp_path / "home",
        db_name="api.db",
        llm_provider="scripted",
        _env_file=None,
    )  # type: ignore[call-arg]
    settings.ensure_dirs()
    db = Database(settings.db_path)
    apply_migrations(db)
    service = ThreadService(db)
    app = create_app(
        settings=settings,
        service=service,
        llm_factory=lambda _settings: ScriptedLLM(default_demo_script()),
    )
    with TestClient(app) as client:
        yield client, settings, service
    db.close()


def _create_project(client: TestClient, tmp_path: Path) -> None:
    response = client.post(
        "/api/v1/projects",
        json={"name": "demo", "path": str(tmp_path / "workspace")},
    )
    assert response.status_code == 201, response.text


def _create_thread(client: TestClient) -> str:
    response = client.post(
        "/api/v1/threads",
        json={"project": "demo", "title": "web task", "goal": "write hello.txt then finish"},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_health_and_static(api: tuple[TestClient, Settings, ThreadService]) -> None:
    client, _settings, _service = api
    health = client.get("/api/v1/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok"
    assert body["schema_version"] >= 1
    assert body["llm"]["provider"] == "scripted"


def test_projects_threads_and_llm(
    api: tuple[TestClient, Settings, ThreadService], tmp_path: Path
) -> None:
    client, _settings, _service = api
    _create_project(client, tmp_path)
    projects = client.get("/api/v1/projects").json()
    assert projects[0]["name"] == "demo"

    thread_id = _create_thread(client)
    threads = client.get("/api/v1/threads").json()
    assert [item["id"] for item in threads] == [thread_id]

    detail = client.get(f"/api/v1/threads/{thread_id}").json()
    assert detail["status"] == "PENDING"
    assert [message["role"] for message in detail["messages"]] == ["user"]

    llm = client.get("/api/v1/llm").json()
    assert llm["provider"] == "scripted"
    assert llm["configured"] is True

    providers = client.get("/api/v1/llm/providers").json()
    assert any(item["id"] == "deepseek" for item in providers)
    models = client.get("/api/v1/llm/models", params={"provider": "deepseek"}).json()
    assert any(item["id"] == "deepseek-chat" for item in models)


def test_run_thread_and_observe_result(
    api: tuple[TestClient, Settings, ThreadService], tmp_path: Path
) -> None:
    client, _settings, _service = api
    _create_project(client, tmp_path)
    thread_id = _create_thread(client)

    started = client.post(
        f"/api/v1/threads/{thread_id}/run",
        json={"mode": "agent", "max_steps": 8},
    )
    assert started.status_code == 202, started.text

    deadline = time.monotonic() + 20
    detail: dict = {}
    while time.monotonic() < deadline:
        detail = client.get(f"/api/v1/threads/{thread_id}").json()
        if detail["status"] in {"COMPLETED", "FAILED"}:
            break
        time.sleep(0.1)
    assert detail["status"] == "COMPLETED", detail
    assert detail["artifacts"][0]["name"] == "hello.txt"
    assert detail["run"]["state"] == "completed"
    assert {step["phase"] for step in detail["steps"]} >= {"llm", "tool"}

    events = client.get(f"/api/v1/threads/{thread_id}/events").json()
    assert any(event["type"] == "llm.usage" for event in events)

    artifact_text = (tmp_path / "workspace" / "hello.txt").read_text(encoding="utf-8")
    assert "lofri agent" in artifact_text

    artifact = detail["artifacts"][0]
    preview = client.get(f"/api/v1/artifacts/{artifact['id']}/text")
    assert preview.status_code == 200
    assert "lofri agent" in preview.json()["content"]


def test_sse_stream_replays_and_done(
    api: tuple[TestClient, Settings, ThreadService], tmp_path: Path
) -> None:
    client, _settings, _service = api
    _create_project(client, tmp_path)
    thread_id = _create_thread(client)
    client.post(f"/api/v1/threads/{thread_id}/run", json={"mode": "agent", "max_steps": 8})
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if client.get(f"/api/v1/threads/{thread_id}").json()["status"] == "COMPLETED":
            break
        time.sleep(0.1)

    received: list[str] = []
    with client.stream(
        "GET", f"/api/v1/threads/{thread_id}/stream", params={"after_seq": 0}
    ) as response:
        assert response.status_code == 200
        for line in response.iter_lines():
            if line:
                received.append(line)
            if "event: done" in received:
                break
            if len(received) > 200:
                break
    assert any("thread.completed" in line for line in received)
    assert "event: done" in received


def test_errors(api: tuple[TestClient, Settings, ThreadService], tmp_path: Path) -> None:
    client, _settings, _service = api
    assert client.get("/api/v1/threads/th_missing").status_code == 404
    assert client.post("/api/v1/threads/th_missing/run", json={}).status_code == 404
    _create_project(client, tmp_path)
    duplicate = client.post(
        "/api/v1/projects", json={"name": "demo", "path": str(tmp_path / "other")}
    )
    assert duplicate.status_code == 409


def test_review_endpoint(
    api: tuple[TestClient, Settings, ThreadService], tmp_path: Path
) -> None:
    client, _settings, _service = api
    _create_project(client, tmp_path)
    response = client.post(
        "/api/v1/review",
        json={
            "project": "demo",
            "base": "main",
            "head": "feature",
            "focus": "tests",
            "auto_run": False,
        },
    )
    assert response.status_code == 201, response.text
    thread_id = response.json()["thread_id"]
    detail = client.get(f"/api/v1/threads/{thread_id}").json()
    assert detail["title"] == "PR review: main...feature"
    assert "main...feature" in str(detail["input"]["goal"])


def test_github_review_dry_run(
    api: tuple[TestClient, Settings, ThreadService], tmp_path: Path
) -> None:
    client, _settings, service = api
    _create_project(client, tmp_path)
    thread_id = _create_thread(client)
    execute_tool(
        service,
        thread_id,
        None,
        "review_submit",
        {
            "verdict": "comment",
            "summary": "looks fine",
            "comments": [],
            "test_suggestions": [],
        },
    )
    response = client.post(
        "/api/v1/github/review",
        json={
            "thread_id": thread_id,
            "repo": "owner/repo",
            "pr": 3,
            "inline": False,
            "dry_run": True,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["dry_run"] is True
    assert body["event"] == "COMMENT"
    assert body["payload"]["event"] == "COMMENT"


def test_approval_endpoints(
    api: tuple[TestClient, Settings, ThreadService], tmp_path: Path
) -> None:
    client, _settings, service = api
    _create_project(client, tmp_path)
    thread_id = _create_thread(client)

    assert service.claim(thread_id, "test-owner")
    step_id, _attempt = service.begin_step(thread_id, 1, phase="tool")
    decision = service.evaluate_tool(thread_id, "shell_exec", {"command": "echo hi"})
    assert decision.kind == "approval"
    approval_id = service.park_tool_call(
        thread_id,
        step_id,
        "shell_exec",
        {"command": "echo hi"},
        "call_test",
        decision,
    )

    pending = client.get("/api/v1/approvals").json()
    assert len(pending) == 1
    assert pending[0]["request"]["tool"] == "shell_exec"
    assert pending[0]["thread_title"] == "web task"

    detail = client.get(f"/api/v1/threads/{thread_id}").json()
    assert detail["status"] == "WAITING_APPROVAL"
    assert detail["approvals"][0]["status"] == "pending"

    decided = client.post(
        f"/api/v1/approvals/{approval_id}/decide",
        json={"decision": "reject", "reason": "not needed", "auto_run": False},
    )
    assert decided.status_code == 200, decided.text
    assert decided.json()["thread_status"] == "PENDING"

    after = client.get(f"/api/v1/threads/{thread_id}").json()
    assert after["status"] == "PENDING"
    assert after["approvals"][0]["status"] == "rejected"


def test_github_webhook(
    api: tuple[TestClient, Settings, ThreadService],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _settings, service = api
    _create_project(client, tmp_path)
    service.update_project_policy("demo", {"github_repo": "owner/repo"})
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "webhook-secret")
    payload = {
        "action": "opened",
        "number": 5,
        "pull_request": {
            "number": 5,
            "title": "Add feature",
            "base": {"ref": "main"},
            "head": {"ref": "feature"},
        },
        "repository": {"full_name": "owner/repo"},
    }
    body = json.dumps(payload).encode("utf-8")
    signature = "sha256=" + hmac.new(b"webhook-secret", body, hashlib.sha256).hexdigest()
    headers = {
        "x-github-event": "pull_request",
        "x-github-delivery": "delivery-1",
        "x-hub-signature-256": signature,
    }
    response = client.post("/api/v1/webhooks/github", content=body, headers=headers)
    assert response.status_code == 202, response.text
    result = response.json()
    assert result["ok"] is True
    assert result["pr"] == 5
    thread_id = result["thread_id"]
    detail = client.get(f"/api/v1/threads/{thread_id}").json()
    assert detail["title"] == "PR review: owner/repo#5"
    for _ in range(50):
        status = client.get(f"/api/v1/threads/{thread_id}").json()["status"]
        if status in {"COMPLETED", "FAILED", "CANCELLED"}:
            break
        time.sleep(0.1)

    duplicate = client.post("/api/v1/webhooks/github", content=body, headers=headers)
    assert duplicate.status_code == 202
    assert duplicate.json()["ignored"] == "duplicate delivery"
    assert len(client.get("/api/v1/threads").json()) == 1

    bad = client.post(
        "/api/v1/webhooks/github",
        content=body,
        headers={**headers, "x-hub-signature-256": "sha256=bad"},
    )
    assert bad.status_code == 401

    monkeypatch.delenv("GITHUB_WEBHOOK_SECRET")
    missing = client.post("/api/v1/webhooks/github", content=body, headers=headers)
    assert missing.status_code == 503


def _shell_resume_script() -> list[LLMResponse]:
    return [
        LLMResponse(
            message={
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_auto",
                        "type": "function",
                        "function": {
                            "name": "shell_exec",
                            "arguments": json.dumps({"command": "echo hi"}),
                        },
                    }
                ],
            },
            finish_reason="tool_calls",
        ),
        LLMResponse(
            message={
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_finish_auto",
                        "type": "function",
                        "function": {
                            "name": "finish",
                            "arguments": json.dumps({"summary": "done"}),
                        },
                    }
                ],
            },
            finish_reason="tool_calls",
        ),
    ]


def _park_shell_approval(
    service: ThreadService, thread_id: str, call_id: str
) -> str:
    assert service.claim(thread_id, "test-owner")
    step_id, _attempt = service.begin_step(thread_id, 1, phase="tool")
    decision = service.evaluate_tool(thread_id, "shell_exec", {"command": "echo hi"})
    return service.park_tool_call(
        thread_id,
        step_id,
        "shell_exec",
        {"command": "echo hi"},
        call_id,
        decision,
    )


def test_approval_auto_resume_executes_approved_call(
    api: tuple[TestClient, Settings, ThreadService], tmp_path: Path
) -> None:
    """Regression: auto_run resumes the run that executes the approved call."""
    _client, settings, service = api
    app = create_app(
        settings=settings,
        service=service,
        llm_factory=lambda _settings: ScriptedLLM(_shell_resume_script()),
    )
    with TestClient(app) as client:
        _create_project(client, tmp_path)
        thread_id = _create_thread(client)
        approval_id = _park_shell_approval(service, thread_id, "call_auto")

        decided = client.post(
            f"/api/v1/approvals/{approval_id}/decide",
            json={"decision": "approve", "auto_run": True},
        )
        assert decided.status_code == 200, decided.text
        body = decided.json()
        assert body["run_error"] is None
        assert body["run_state"] == "running"

        status = "PENDING"
        for _ in range(200):
            status = client.get(f"/api/v1/threads/{thread_id}").json()["status"]
            if status in {"COMPLETED", "FAILED", "CANCELLED"}:
                break
            time.sleep(0.05)
        assert status == "COMPLETED", f"thread stuck at {status}"

        call = service.get_tool_call("call_auto")
        assert call is not None
        assert call["status"] == "succeeded"
        result = json.loads(call["result_json"])
        assert result["returncode"] == 0
        assert "hi" in result["stdout"]


def test_approval_auto_run_false_stays_pending(
    api: tuple[TestClient, Settings, ThreadService], tmp_path: Path
) -> None:
    client, _settings, service = api
    _create_project(client, tmp_path)
    thread_id = _create_thread(client)
    approval_id = _park_shell_approval(service, thread_id, "call_no_auto")

    decided = client.post(
        f"/api/v1/approvals/{approval_id}/decide",
        json={"decision": "approve", "auto_run": False},
    )
    assert decided.status_code == 200, decided.text
    body = decided.json()
    assert body["run_error"] is None
    assert body["run_state"] is None

    time.sleep(0.1)
    status = client.get(f"/api/v1/threads/{thread_id}").json()["status"]
    assert status == "PENDING"


def test_approval_auto_run_surfaces_resume_error(
    api: tuple[TestClient, Settings, ThreadService],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _client, settings, service = api
    app = create_app(
        settings=settings,
        service=service,
        llm_factory=lambda _settings: ScriptedLLM(_shell_resume_script()),
    )
    with TestClient(app) as client:
        _create_project(client, tmp_path)
        thread_id = _create_thread(client)
        approval_id = _park_shell_approval(service, thread_id, "call_conflict")

        def fail_resume(_thread_id: str) -> None:
            raise ConflictError("previous run is still stopping")

        monkeypatch.setattr(app.state.run_manager, "resume", fail_resume)

        decided = client.post(
            f"/api/v1/approvals/{approval_id}/decide",
            json={"decision": "approve", "auto_run": True},
        )
        assert decided.status_code == 200, decided.text
        body = decided.json()
        assert body["run_state"] is None
        assert body["run_error"] == "previous run is still stopping"
        assert body["thread_status"] == "PENDING"
