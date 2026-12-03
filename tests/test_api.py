from __future__ import annotations

import hashlib
import hmac
import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from lofri.config import Settings
from lofri.llm.client import ScriptedLLM, default_demo_script
from lofri.server.app import create_app
from lofri.service.thread_service import ThreadService
from lofri.store import Database, apply_migrations, repo_approvals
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


def test_thread_detail_hides_legacy_pending_approval(
    api: tuple[TestClient, Settings, ThreadService], tmp_path: Path
) -> None:
    client, _settings, service = api
    _create_project(client, tmp_path)
    thread_id = _create_thread(client)

    with service.db.transaction() as conn:
        repo_approvals.create_approval(
            conn,
            thread_id=thread_id,
            tool_call_id=None,
            request={"tool": "shell_exec"},
        )

    detail = client.get(f"/api/v1/threads/{thread_id}").json()
    assert detail["status"] == "PENDING"
    assert detail["approvals"] == []


def test_recover_rejects_a_live_run(
    api: tuple[TestClient, Settings, ThreadService],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _settings, service = api
    _create_project(client, tmp_path)
    thread_id = _create_thread(client)
    run_manager = client.app.state.run_manager
    monkeypatch.setattr(
        run_manager,
        "get",
        lambda target: SimpleNamespace(state="running") if target == thread_id else None,
    )

    response = client.post(f"/api/v1/threads/{thread_id}/recover")
    assert response.status_code == 409
    assert "cancel it instead" in response.json()["detail"]


def test_semantic_watchdog_session_and_question_api(
    api: tuple[TestClient, Settings, ThreadService],
) -> None:
    client, _settings, _service = api
    report = client.get("/api/v1/superagent/watchdog")
    assert report.status_code == 200, report.text
    assert report.json()["semantic"] == {"status": "idle"}

    run = client.post("/api/v1/superagent/watchdog/run")
    assert run.status_code == 200, run.text
    assert run.json()["semantic"]["classification"] == "needs_human"

    asked = client.post(
        "/api/v1/superagent/watchdog/ask",
        json={"question": "Why is no work currently stuck?"},
    )
    assert asked.status_code == 200, asked.text
    session = client.get("/api/v1/superagent/watchdog/session")
    assert session.status_code == 200, session.text
    detail = session.json()
    assert detail["kind"] == "watchdog"
    assert any(
        item["payload"].get("kind") == "watchdog_question"
        and "Why is no work" in str(item["content"])
        for item in detail["messages"]
    )
    invalid = client.post("/api/v1/superagent/watchdog/ask", json={"question": ""})
    assert invalid.status_code == 422

def test_display_path_hides_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from lofri.server.app import _display_path

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    assert _display_path(home / ".lofri" / "lofri.db") == "~/.lofri/lofri.db"
    outside = tmp_path / "outside.db"
    assert _display_path(outside) == str(outside)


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
    assert threads[0]["error"] is None
    assert threads[0]["used_usd"] == 0.0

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
    opencode_models = client.get(
        "/api/v1/llm/models", params={"provider": "opencode-go"}
    ).json()
    if opencode_models:
        assert all(isinstance(item["free"], bool) for item in opencode_models)
        assert any(item["free"] for item in opencode_models)


def test_run_thread_and_observe_result(
    api: tuple[TestClient, Settings, ThreadService], tmp_path: Path
) -> None:
    client, _settings, service = api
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
        # The thread turns COMPLETED inside the worker; the run record settles
        # only after the supervisor reaps it, so wait for both.
        if (
            detail["status"] in {"COMPLETED", "FAILED"}
            and detail["run"]["state"] != "running"
        ):
            break
        time.sleep(0.1)
    assert detail["status"] == "COMPLETED", detail
    assert detail["artifacts"][0]["name"] == "hello.txt"
    assert detail["run"]["state"] == "completed"
    assert {step["phase"] for step in detail["steps"]} >= {"llm", "tool"}

    events = client.get(f"/api/v1/threads/{thread_id}/events").json()
    assert any(event["type"] == "llm.usage" for event in events)

    workspace = service.get_thread(thread_id)["workspace_dir"]
    artifact_text = (Path(str(workspace)) / "hello.txt").read_text(encoding="utf-8")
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


def test_approval_destructive_requires_ack(
    api: tuple[TestClient, Settings, ThreadService], tmp_path: Path
) -> None:
    client, _settings, service = api
    _create_project(client, tmp_path)
    thread_id = _create_thread(client)
    assert service.claim(thread_id, "test-owner")
    step_id, _attempt = service.begin_step(thread_id, 1, phase="tool")
    decision = service.evaluate_tool(
        thread_id, "shell_exec", {"command": "rm -rf build"}
    )
    approval_id = service.park_tool_call(
        thread_id,
        step_id,
        "shell_exec",
        {"command": "rm -rf build"},
        "call_destructive",
        decision,
    )
    pending = client.get("/api/v1/approvals").json()
    assert pending[0]["risk_class"] == "destructive"

    refused = client.post(
        f"/api/v1/approvals/{approval_id}/decide",
        json={"decision": "approve", "auto_run": False},
    )
    assert refused.status_code == 409, refused.text

    accepted = client.post(
        f"/api/v1/approvals/{approval_id}/decide",
        json={
            "decision": "approve",
            "auto_run": False,
            "ack_destructive": True,
        },
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["decision"] == "approve"


def test_superagent_router_stream(
    api: tuple[TestClient, Settings, ThreadService],
) -> None:
    client, _settings, _service = api
    with client.stream("GET", "/api/v1/superagent/stream") as response:
        assert response.status_code == 200
        for line in response.iter_lines():
            if line.startswith("data:"):
                payload = json.loads(line[5:].strip())
                assert "session" in payload
                assert "candidates" in payload
                break


def test_superagent_issue_webhook(
    api: tuple[TestClient, Settings, ThreadService],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from lofri.superagent import SuperagentService

    client, _settings, service = api
    _create_project(client, tmp_path)
    superagent = SuperagentService(service.db, service)
    source_id = superagent.create_source(
        "github",
        "owner/repo",
        {"repo": "owner/repo", "project": "demo", "channel_dry_run": True},
    )
    policy = superagent.create_policy("observe", [])
    superagent.set_source_policy(source_id, policy, allowed=["alice"])

    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "webhook-secret")
    payload = {
        "action": "opened",
        "issue": {
            "id": 9001,
            "number": 12,
            "title": "Add docs",
            "body": "Please add a quickstart",
            "user": {"login": "alice"},
        },
        "repository": {"full_name": "owner/repo"},
    }
    body = json.dumps(payload).encode("utf-8")
    signature = "sha256=" + hmac.new(b"webhook-secret", body, hashlib.sha256).hexdigest()
    headers = {
        "x-github-event": "issues",
        "x-github-delivery": "sa-delivery-1",
        "x-hub-signature-256": signature,
    }
    response = client.post("/api/v1/webhooks/github", content=body, headers=headers)
    assert response.status_code == 202, response.text
    result = response.json()["superagent"]
    assert result["ok"] is True
    assert result["ticket_id"]
    ticket = superagent.get_ticket(result["ticket_id"])
    assert ticket["state"] == "open"
    assert result["channel"]["dry_run"] is True


def _pr_webhook(
    client: TestClient,
    *,
    action: str,
    number: int,
    delivery: str,
    merged: bool = False,
) -> dict[str, Any]:
    payload = {
        "action": action,
        "pull_request": {
            "number": number,
            "title": "Add feature",
            "merged": merged,
            "base": {"ref": "main"},
            "head": {"ref": "feature"},
        },
        "repository": {"full_name": "owner/repo"},
    }
    body = json.dumps(payload).encode("utf-8")
    signature = "sha256=" + hmac.new(b"webhook-secret", body, hashlib.sha256).hexdigest()
    response = client.post(
        "/api/v1/webhooks/github",
        content=body,
        headers={
            "x-github-event": "pull_request",
            "x-github-delivery": delivery,
            "x-hub-signature-256": signature,
        },
    )
    assert response.status_code == 202, response.text
    return response.json()


def test_superagent_pr_webhook_ends_ticket(
    api: tuple[TestClient, Settings, ThreadService],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """merged/closed must reach the Superagent intake, not the legacy action filter."""
    from lofri.superagent import SuperagentService

    client, _settings, service = api
    _create_project(client, tmp_path)
    superagent = SuperagentService(service.db, service)
    source_id = superagent.create_source(
        "github", "owner/repo", {"repo": "owner/repo", "project": "demo"}
    )
    policy = superagent.create_policy("observe", [])
    superagent.set_source_policy(source_id, policy, allowed=["alice"])
    sa_thread = superagent.create_thread(source_id, "owner/repo#3", "PR ticket")
    trigger_id = superagent.ingest_trigger(
        sa_thread,
        external_id="pr-ticket-3",
        kind="issues",
        actor="alice",
        payload={"title": "PR ticket", "body": "Do the work"},
    )["trigger_id"]
    ticket_id = superagent.evaluate(trigger_id)["ticket_id"]
    superagent.link_pull_request(ticket_id, repo_name="owner/repo", number=3)
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "webhook-secret")

    merged = _pr_webhook(
        client, action="closed", number=3, delivery="pr-merged-1", merged=True
    )
    assert merged["superagent"]["pull_request"]["outcome"] == "pr_merged"
    ticket = superagent.get_ticket(ticket_id)
    assert ticket["state"] == "ended"
    assert ticket["outcome"] == "pr_merged"
    assert ticket["stage"] == "ended"

    duplicate = _pr_webhook(
        client, action="closed", number=3, delivery="pr-merged-2", merged=True
    )
    assert duplicate["superagent"]["pull_request"]["already_ended"] is True

    reopened = _pr_webhook(
        client, action="reopened", number=3, delivery="pr-reopened-1"
    )
    assert reopened["superagent"]["pull_request"]["outcome"] == "pr_reopened"
    ticket = superagent.get_ticket(ticket_id)
    assert ticket["state"] == "open"
    assert ticket["stage"] == "person/review"
    assert ticket["outcome"] is None
    assert ticket["ended_at"] is None
    events = [
        event["type"]
        for event in superagent.ticket_detail(ticket_id)["events"]
    ]
    assert "ticket.pr_reopened" in events

    closed = _pr_webhook(client, action="closed", number=3, delivery="pr-closed-1")
    assert closed["superagent"]["pull_request"]["outcome"] == "pr_closed"
    assert superagent.get_ticket(ticket_id)["outcome"] == "pr_closed"


def test_superagent_source_rejects_missing_project(
    api: tuple[TestClient, Settings, ThreadService], tmp_path: Path
) -> None:
    client, _settings, _service = api
    _create_project(client, tmp_path)
    response = client.post(
        "/api/v1/superagent/sources",
        json={
            "kind": "github",
            "name": "owner/ghost",
            "config": {"repo": "owner/ghost", "project": "ghost"},
        },
    )
    assert response.status_code == 404, response.text
    assert "ghost" in response.json()["detail"]
    assert client.get("/api/v1/superagent/sources").json() == []


def test_pr_webhook_keeps_legacy_review_with_superagent_source(
    api: tuple[TestClient, Settings, ThreadService],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from lofri.superagent import SuperagentService

    client, _settings, service = api
    _create_project(client, tmp_path)
    service.update_project_policy("demo", {"github_repo": "owner/repo"})
    superagent = SuperagentService(service.db, service)
    superagent.create_source(
        "github", "owner/repo", {"repo": "owner/repo", "project": "demo"}
    )
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "webhook-secret")

    result = _pr_webhook(
        client, action="opened", number=5, delivery="pr-opened-1"
    )
    assert result["pr"] == 5
    assert result["thread_id"]
    assert result["superagent"]["ok"] is True
    detail = client.get(f"/api/v1/threads/{result['thread_id']}").json()
    assert detail["title"] == "PR review: owner/repo#5"


def test_superagent_executor_run_reports_ready(
    api: tuple[TestClient, Settings, ThreadService], tmp_path: Path
) -> None:
    from lofri.superagent import SuperagentService

    client, _settings, service = api
    _create_project(client, tmp_path)
    superagent = SuperagentService(service.db, service)
    source_id = superagent.create_source(
        "github", "owner/bridge", {"repo": "owner/bridge", "project": "demo"}
    )
    policy = superagent.create_policy("observe", [])
    superagent.set_source_policy(source_id, policy, allowed=["alice"])
    thread_id = superagent.create_thread(source_id, "owner/bridge#1", "Bridge ticket")
    trigger_id = superagent.ingest_trigger(
        thread_id,
        external_id="bridge-1",
        kind="issues",
        actor="alice",
        payload={"title": "Bridge ticket", "body": "Do the work"},
    )["trigger_id"]
    ticket_id = superagent.evaluate(trigger_id)["ticket_id"]
    assignment = superagent.assign_ticket(ticket_id, project_name="demo")

    started = client.post(
        f"/api/v1/superagent/assignments/{assignment['assignment_id']}/run"
    )
    assert started.status_code == 200, started.text
    assert started.json()["run_state"] == "running"

    for _ in range(200):
        thread = client.get(
            f"/api/v1/threads/{assignment['executor_thread_id']}"
        ).json()
        ticket = superagent.get_ticket(ticket_id)
        if thread["status"] == "COMPLETED" and ticket["state"] == "ended":
            break
        time.sleep(0.05)
    assert thread["status"] == "COMPLETED"
    ticket = superagent.get_ticket(ticket_id)
    assert ticket["state"] == "ended"
    assert ticket["outcome"] == "completed"
    detail = superagent.ticket_detail(ticket_id)
    assert detail["reports"][-1]["kind"] == "ready"


def test_attention_answer_wakes_idle_executor_through_effects(
    api: tuple[TestClient, Settings, ThreadService], tmp_path: Path
) -> None:
    from lofri.store import repo_router
    from lofri.superagent import SuperagentService
    from lofri.superagent.router import RouterEngine

    client, _settings, service = api
    _create_project(client, tmp_path)
    superagent = SuperagentService(service.db, service)
    source_id = superagent.create_source(
        "github", "owner/wake", {"repo": "owner/wake", "project": "demo"}
    )
    policy = superagent.create_policy("observe", [])
    superagent.set_source_policy(source_id, policy, allowed=["alice"])
    thread_id = superagent.create_thread(source_id, "owner/wake#1", "Wake ticket")
    trigger_id = superagent.ingest_trigger(
        thread_id,
        external_id="wake-1",
        kind="issues",
        actor="alice",
        payload={"title": "Wake ticket", "body": "Resume after the answer"},
    )["trigger_id"]
    ticket_id = superagent.evaluate(trigger_id)["ticket_id"]
    assignment = superagent.assign_ticket(ticket_id, project_name="demo")
    executor_thread_id = str(assignment["executor_thread_id"])
    owner = "idle-executor-test"
    assert service.claim(executor_thread_id, owner, ttl_s=30.0)
    service.suspend(executor_thread_id, "idle for test", owner=owner)
    superagent.report(
        assignment["assignment_id"],
        kind="blocked",
        summary="need a decision",
        question="Which option?",
    )
    attention_id = superagent.list_attentions()[0]["id"]

    router = RouterEngine(service.db, superagent)
    with service.db.transaction() as conn:
        for effect in repo_router.list_effects(conn, kind="launch"):
            repo_router.mark_effect(conn, str(effect["id"]), state="done")

    answered = client.post(
        f"/api/v1/superagent/attentions/{attention_id}/answer",
        json={"answer": "Option B", "actor": "alice"},
    )
    assert answered.status_code == 200, answered.text

    first_pass = client.post("/api/v1/superagent/passes")
    assert first_pass.status_code == 200, first_pass.text
    assert service.get_thread(executor_thread_id)["status"] == "SUSPENDED"
    assert router.list_inputs(ticket_id)[-1]["delivered_at"]
    assert client.app.state.run_manager.get(executor_thread_id) is None

    second_pass = client.post("/api/v1/superagent/passes")
    assert second_pass.status_code == 200, second_pass.text
    deadline = time.monotonic() + 20
    detail: dict = {}
    while time.monotonic() < deadline:
        detail = client.get(f"/api/v1/threads/{executor_thread_id}").json()
        if (
            detail["status"] == "COMPLETED"
            and detail["run"]["state"] != "running"
            and superagent.get_ticket(ticket_id)["state"] == "ended"
        ):
            break
        time.sleep(0.05)
    assert detail["status"] == "COMPLETED", detail
    assert any(
        "Answer to your question (Which option?): Option B" in message["content"]
        for message in detail["messages"]
    )
    reports = superagent.ticket_detail(ticket_id)["reports"]
    assert [report["kind"] for report in reports] == ["blocked", "ready"]
    assert superagent.get_ticket(ticket_id)["state"] == "ended"


def test_context_only_input_does_not_resume_ended_ticket(
    api: tuple[TestClient, Settings, ThreadService], tmp_path: Path
) -> None:
    from lofri.store import repo_router, repo_superagent
    from lofri.superagent import SuperagentService
    from lofri.superagent.router import RouterEngine

    client, _settings, service = api
    _create_project(client, tmp_path)
    superagent = SuperagentService(service.db, service)
    source_id = superagent.create_source(
        "github", "owner/context", {"repo": "owner/context", "project": "demo"}
    )
    policy = superagent.create_policy("observe", [])
    superagent.set_source_policy(source_id, policy, allowed=["alice"])
    thread_id = superagent.create_thread(source_id, "owner/context#1", "Context ticket")
    trigger_id = superagent.ingest_trigger(
        thread_id,
        external_id="context-1",
        kind="issues",
        actor="alice",
        payload={"title": "Context ticket", "body": "Finish the original work"},
    )["trigger_id"]
    ticket_id = superagent.evaluate(trigger_id)["ticket_id"]
    assignment = superagent.assign_ticket(ticket_id, project_name="demo")
    executor_thread_id = str(assignment["executor_thread_id"])
    owner = "context-only-test"
    assert service.claim(executor_thread_id, owner, ttl_s=30.0)
    service.suspend(executor_thread_id, "idle for test", owner=owner)
    superagent.report(assignment["assignment_id"], kind="ready", summary="done")
    assert superagent.get_ticket(ticket_id)["state"] == "ended"

    context_thread_id = superagent.create_thread(
        source_id, "owner/context#2", "Related context"
    )
    with service.db.transaction() as conn:
        repo_superagent.create_subscription(
            conn, ticket_id=ticket_id, thread_id=context_thread_id, context_only=True
        )
    superagent.ingest_trigger(
        context_thread_id,
        external_id="context-2",
        kind="issue_comment",
        actor="alice",
        payload={"title": "Related", "body": "Background context only"},
    )
    router = RouterEngine(service.db, superagent)
    inputs = router.list_inputs(ticket_id)
    assert len(inputs) == 1
    assert inputs[0]["kind"] == "context"
    assert superagent.get_ticket(ticket_id)["state"] == "ended"
    assert superagent.ticket_detail(ticket_id)["assignments"][0]["state"] == "ended"

    with service.db.transaction() as conn:
        for effect in repo_router.list_effects(conn, kind="launch"):
            repo_router.mark_effect(conn, str(effect["id"]), state="done")
    passed = client.post("/api/v1/superagent/passes")
    assert passed.status_code == 200, passed.text

    assert router.list_inputs(ticket_id)[0]["delivered_at"]
    assert superagent.get_ticket(ticket_id)["state"] == "ended"
    assert superagent.ticket_detail(ticket_id)["assignments"][0]["state"] == "ended"
    assert service.get_thread(executor_thread_id)["status"] == "SUSPENDED"
    assert client.app.state.run_manager.get(executor_thread_id) is None
    assert not any(
        item["kind"] == "launch" and item["state"] == "pending"
        for item in router.list_effects()
    )
    assert any(
        "Background context only" in str(message.get("content") or "")
        for message in service.list_messages(executor_thread_id)
    )


def test_router_api(
    api: tuple[TestClient, Settings, ThreadService], tmp_path: Path
) -> None:
    from lofri.superagent import SuperagentService

    client, _settings, service = api
    _create_project(client, tmp_path)
    superagent = SuperagentService(service.db, service)
    source_id = superagent.create_source(
        "github", "owner/router", {"repo": "owner/router", "project": "demo"}
    )
    policy = superagent.create_policy("observe", [])
    superagent.set_source_policy(source_id, policy, allowed=["alice"])
    thread_id = superagent.create_thread(source_id, "owner/router#1", "Router API")
    trigger_id = superagent.ingest_trigger(
        thread_id,
        external_id="router-api-1",
        kind="issues",
        actor="alice",
        payload={"title": "Router API", "body": "route me"},
    )["trigger_id"]

    created = client.post(
        "/api/v1/superagent/candidates",
        json={"trigger_id": trigger_id, "strength": "explicit"},
    )
    assert created.status_code == 200, created.text
    candidate_id = created.json()["candidate_id"]
    delivered = client.post(f"/api/v1/superagent/candidates/{candidate_id}/deliver")
    assert delivered.status_code == 200, delivered.text
    routed = client.post(
        "/api/v1/superagent/router/route",
        json={
            "decisions": [
                {
                    "candidate_id": candidate_id,
                    "kind": "accept",
                    "reason": "explicit API request",
                }
            ]
        },
    )
    assert routed.status_code == 200, routed.text
    assert routed.json()["results"][0]["ticket_id"]
    assert client.get("/api/v1/superagent/router").status_code == 200
    assert client.get("/api/v1/superagent/route-decisions").json()[0]["kind"] == "accept"


def test_superagent_source_and_policy_api(
    api: tuple[TestClient, Settings, ThreadService], tmp_path: Path
) -> None:
    client, _settings, _service = api
    _create_project(client, tmp_path)
    created = client.post(
        "/api/v1/superagent/sources",
        json={
            "kind": "github",
            "name": "owner/config",
            "config": {"repo": "owner/config", "project": "demo"},
            "allowed": ["alice"],
            "bots": [],
            "admission": {"unlisted": "inferred"},
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["allowed"] == ["alice"]

    published = client.put(
        "/api/v1/superagent/policy",
        json={"mode": "auto", "rules": [{"id": "fix", "keywords": ["fix"]}]},
    )
    assert published.status_code == 200, published.text
    assert published.json()["mode"] == "auto"
    listed = client.get("/api/v1/superagent/sources")
    assert listed.status_code == 200
    assert listed.json()[0]["allowed"] == ["alice"]


def test_superagent_ticket_api(
    api: tuple[TestClient, Settings, ThreadService], tmp_path: Path
) -> None:
    from lofri.superagent import SuperagentService

    client, _settings, service = api
    _create_project(client, tmp_path)
    superagent = SuperagentService(service.db, service)
    source_id = superagent.create_source(
        "github", "owner/api", {"repo": "owner/api", "project": "demo"}
    )
    policy = superagent.create_policy("observe", [])
    superagent.set_source_policy(source_id, policy, allowed=["alice"])
    thread_id = superagent.create_thread(source_id, "owner/api#1", "API ticket")
    trigger_id = superagent.ingest_trigger(
        thread_id,
        external_id="api-1",
        kind="issue",
        actor="alice",
        payload={"title": "API ticket"},
    )["trigger_id"]
    ticket_id = superagent.evaluate(trigger_id)["ticket_id"]
    assignment = superagent.assign_ticket(ticket_id, project_name="demo")

    listed = client.get("/api/v1/superagent/tickets")
    assert listed.status_code == 200
    assert any(item["id"] == ticket_id for item in listed.json())

    detail = client.get(f"/api/v1/superagent/tickets/{ticket_id}")
    assert detail.status_code == 200
    assert detail.json()["ticket"]["id"] == ticket_id

    thread_list = client.get("/api/v1/superagent/threads")
    assert thread_list.status_code == 200
    assert thread_list.json()[0]["id"] == thread_id
    thread_detail = client.get(f"/api/v1/superagent/threads/{thread_id}")
    assert thread_detail.status_code == 200
    assert thread_detail.json()["ticket"]["id"] == ticket_id
    assert client.get("/api/v1/superagent/evals").status_code == 200
    assert client.get("/api/v1/superagent/policy").status_code == 200

    reported = client.post(
        f"/api/v1/superagent/assignments/{assignment['assignment_id']}/reports",
        json={"kind": "blocked", "summary": "need choice", "question": "Which DB?"},
    )
    assert reported.status_code == 200, reported.text
    attention_id = reported.json()["attention_id"]
    assert attention_id
    pending_attentions = client.get("/api/v1/superagent/attentions?status=open")
    assert pending_attentions.status_code == 200
    assert any(item["id"] == attention_id for item in pending_attentions.json())

    answered = client.post(
        f"/api/v1/superagent/attentions/{attention_id}/answer",
        json={"answer": "SQLite", "actor": "alice"},
    )
    assert answered.status_code == 200, answered.text
    assert answered.json()["status"] == "answered"

    stopped = client.post(f"/api/v1/superagent/tickets/{ticket_id}/stop")
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["state"] == "ended"
