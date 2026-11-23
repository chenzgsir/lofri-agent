from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from lofri.cli import app
from lofri.config import Settings
from lofri.errors import WorkerCrashed
from lofri.llm.client import LLMResponse, LLMUsage, ScriptedLLM, default_demo_script
from lofri.runner.supervisor import WorkerSupervisor
from lofri.scheduler.dispatch import Scheduler
from lofri.server.app import create_app
from lofri.server.runs import RunManager
from lofri.service.thread_service import ThreadService
from lofri.store import Database, apply_migrations, repo_leases


def _manager(service: ThreadService, settings: Settings) -> RunManager:
    return RunManager(
        service,
        settings,
        llm_factory=lambda _settings: ScriptedLLM(default_demo_script()),
    )


def _thread(
    service: ThreadService,
    settings: Settings,
    *,
    title: str = "sched",
    goal: str = "write hello.txt then finish",
    priority: int = 1,
) -> str:
    service.ensure_project("sched", settings.workspaces_dir / "sched")
    return service.create_thread(
        project_name="sched",
        title=title,
        goal=goal,
        priority=priority,
        isolate_workspace=True,
    )


def _status(service: ThreadService, thread_id: str) -> str:
    row = service.get_thread(thread_id)
    assert row is not None
    return str(row["status"])


def _attempt(service: ThreadService, thread_id: str) -> int:
    row = service.get_thread(thread_id)
    assert row is not None
    return int(row["attempt"])


def _settle(manager: RunManager, thread_ids: list[str], timeout_s: float = 60.0) -> None:
    for thread_id in thread_ids:
        record = manager.wait(thread_id, timeout_s=timeout_s)
        assert record is not None and record.state != "running", thread_id


def test_dispatch_starts_pending_by_priority(service: ThreadService, settings: Settings) -> None:
    low = _thread(service, settings, title="low", priority=1)
    high = _thread(service, settings, title="high", priority=9)
    mid = _thread(service, settings, title="mid", priority=5)

    manager = _manager(service, settings)
    dispatch = Scheduler(service, manager, max_concurrent=3)
    started = dispatch.tick()
    assert started == [high, mid, low]

    _settle(manager, started)
    for thread_id in started:
        assert _status(service, thread_id) == "COMPLETED"
    assert dispatch.dispatched == 3
    assert dispatch.blocked == {}


def test_dispatch_respects_max_concurrent(service: ThreadService, settings: Settings) -> None:
    first = _thread(service, settings, title="first", priority=9)
    second = _thread(service, settings, title="second", priority=5)

    manager = _manager(service, settings)
    dispatch = Scheduler(service, manager, max_concurrent=1)
    assert dispatch.tick() == [first]
    assert dispatch.tick() == []
    assert _status(service, second) == "PENDING"

    _settle(manager, [first])
    assert dispatch.tick() == [second]
    _settle(manager, [second])
    assert _status(service, second) == "COMPLETED"


def test_dispatch_skips_thread_held_by_a_live_lease(
    service: ThreadService, settings: Settings, db: Database
) -> None:
    thread_id = _thread(service, settings)
    resource = repo_leases.thread_resource(thread_id)
    with db.transaction() as conn:
        assert repo_leases.try_acquire(conn, resource=resource, owner="other-worker", ttl_s=30.0)

    manager = _manager(service, settings)
    dispatch = Scheduler(service, manager, max_concurrent=2)
    assert dispatch.tick() == []
    assert _status(service, thread_id) == "PENDING"
    assert manager.get(thread_id) is None

    with db.transaction() as conn:
        repo_leases.release(conn, resource, "other-worker")
    assert dispatch.tick() == [thread_id]
    _settle(manager, [thread_id])


def test_two_dispatchers_race_yields_exactly_one_worker(
    service: ThreadService, settings: Settings
) -> None:
    """Lease contention: two connections pick the same PENDING row at once."""
    thread_id = _thread(service, settings)
    other_db = Database(settings.db_path)
    other_service = ThreadService(other_db, home=settings.home)
    barrier = threading.Barrier(2)
    picked: dict[str, list[str]] = {}
    failures: dict[str, str] = {}

    def race(name: str, svc: ThreadService) -> None:
        try:
            dispatch = Scheduler(svc, _manager(svc, settings), max_concurrent=2)
            barrier.wait(timeout=10)
            picked[name] = dispatch.tick()
            _settle(dispatch.run_manager, picked[name])
        except BaseException as exc:  # surfaced on the main thread
            failures[name] = f"{type(exc).__name__}: {exc}"

    workers = [
        threading.Thread(target=race, args=("a", service), daemon=True),
        threading.Thread(target=race, args=("b", other_service), daemon=True),
    ]
    try:
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=90)
            assert not worker.is_alive(), "dispatcher did not settle"
        assert failures == {}

        assert picked["a"] == [thread_id] or picked["b"] == [thread_id]
        assert _status(service, thread_id) == "COMPLETED"
        assert _attempt(service, thread_id) == 1, "the thread ran twice"
        claims = [
            event
            for event in service.list_events(thread_id, limit=1000)
            if event.type == "scheduler.claimed"
        ]
        assert len(claims) == 1
        step_numbers = [int(step["step_no"]) for step in service.list_steps(thread_id)]
        assert len(step_numbers) == len(set(step_numbers)), "steps were replayed twice"
    finally:
        other_db.close()


def test_crashed_thread_is_recovered_then_redispatched(
    service: ThreadService, settings: Settings
) -> None:
    """kill -9 equivalent: RUNNING + stale lease must come back via the scheduler."""
    thread_id = _thread(service, settings)
    with pytest.raises(WorkerCrashed) as excinfo:
        WorkerSupervisor(
            service,
            thread_id,
            mode="fake",
            steps=3,
            crash_after=1,
            heartbeat_s=0.2,
            timeout_s=30.0,
            lease_ttl_s=30.0,
        ).run()
    assert excinfo.value.exit_code == 9

    assert _status(service, thread_id) == "RUNNING"
    assert _attempt(service, thread_id) == 1
    assert service.recover_leases()

    manager = _manager(service, settings)
    dispatch = Scheduler(service, manager, max_concurrent=2)
    assert dispatch.tick() == [], "a live lease must block re-dispatch"

    assert service.recover(force=True) == [thread_id]
    assert _status(service, thread_id) == "PENDING"
    assert dispatch.tick() == [thread_id]
    _settle(manager, [thread_id])

    assert _status(service, thread_id) == "COMPLETED"
    assert _attempt(service, thread_id) == 2


def test_blocked_thread_is_not_retried_every_tick(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _thread(service, settings, goal="write a docx word report")
    manager = _manager(service, settings.model_copy(update={"auto_provision": False}))
    dispatch = Scheduler(service, manager, max_concurrent=2)

    assert dispatch.tick() == []
    assert thread_id in dispatch.blocked
    assert "CapabilityError" in dispatch.blocked[thread_id]
    assert _status(service, thread_id) == "PENDING"
    before = len(service.list_events(thread_id, limit=1000))

    assert dispatch.tick() == []
    assert dispatch.tick() == []
    assert len(service.list_events(thread_id, limit=1000)) == before
    assert manager.get(thread_id) is None


def test_blocked_thread_retries_after_the_cause_is_fixed(
    service: ThreadService, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The block reason says to run `lofri llm use`; doing so must unblock it."""
    monkeypatch.setenv("LOFRI_HOME", str(settings.home))
    monkeypatch.setenv("LOFRI_DB_NAME", settings.db_name)
    thread_id = _thread(service, settings)
    manager = RunManager(service, settings)
    dispatch = Scheduler(service, manager, max_concurrent=2, retry_blocked_every=3)

    assert dispatch.tick() == []
    assert "ConfigError" in dispatch.blocked[thread_id]
    assert dispatch.tick() == []
    assert dispatch.tick() == []

    fixed = CliRunner().invoke(app, ["llm", "use", "scripted"])
    assert fixed.exit_code == 0, fixed.output
    assert dispatch.tick() == [thread_id]
    _settle(manager, [thread_id])
    assert _status(service, thread_id) == "COMPLETED"
    assert dispatch.blocked == {}


def test_terminal_threads_are_never_redispatched(
    service: ThreadService, settings: Settings
) -> None:
    thread_id = _thread(service, settings)
    manager = _manager(service, settings)
    dispatch = Scheduler(service, manager, max_concurrent=2)
    assert dispatch.tick() == [thread_id]
    _settle(manager, [thread_id])

    for _ in range(3):
        assert dispatch.tick() == []
    assert dispatch.dispatched == 1
    assert _attempt(service, thread_id) == 1


def test_scheduler_status_endpoint(tmp_path: Path) -> None:
    settings = Settings(
        home=tmp_path / "home",
        db_name="sched.db",
        llm_provider="scripted",
        _env_file=None,
    )  # type: ignore[call-arg]
    settings.ensure_dirs()
    db = Database(settings.db_path)
    apply_migrations(db)
    service = ThreadService(db, home=settings.home)
    application = create_app(
        settings=settings,
        service=service,
        llm_factory=lambda _s: ScriptedLLM(default_demo_script()),
    )
    try:
        with TestClient(application) as client:
            body = client.get("/api/v1/scheduler").json()
            assert body["running"] is False
            assert body["enabled"] is False
            assert body["max_concurrent"] == settings.scheduler_max_concurrent
            assert body["active"] == 0
            assert body["dispatched"] == 0
            assert body["blocked"] == {}
            assert body["pending"] == 0
    finally:
        db.close()


def test_web_auto_dispatches_a_submitted_thread(tmp_path: Path) -> None:
    settings = Settings(
        home=tmp_path / "home",
        db_name="auto.db",
        llm_provider="scripted",
        scheduler_interval_s=0.1,
        _env_file=None,
    )  # type: ignore[call-arg]
    settings.ensure_dirs()
    db = Database(settings.db_path)
    apply_migrations(db)
    service = ThreadService(db, home=settings.home)
    application = create_app(
        settings=settings,
        service=service,
        llm_factory=lambda _s: ScriptedLLM(default_demo_script()),
        enable_passes=True,
        enable_scheduler=True,
    )
    try:
        with TestClient(application) as client:
            assert (
                client.post(
                    "/api/v1/projects",
                    json={"name": "auto", "path": str(tmp_path / "ws")},
                ).status_code
                == 201
            )
            created = client.post(
                "/api/v1/threads",
                json={"project": "auto", "title": "auto", "goal": "write hello.txt then finish"},
            )
            assert created.status_code == 201, created.text
            thread_id = created.json()["id"]

            deadline = time.monotonic() + 60.0
            status = "PENDING"
            while time.monotonic() < deadline:
                status = client.get(f"/api/v1/threads/{thread_id}").json()["status"]
                if status in {"COMPLETED", "FAILED", "CANCELLED"}:
                    break
                time.sleep(0.1)
            assert status == "COMPLETED", status

            body = client.get("/api/v1/scheduler").json()
            assert body["running"] is True
            assert body["enabled"] is True
            assert body["dispatched"] >= 1
            assert body["pending"] == 0
            row = service.get_thread(thread_id)
            assert row is not None
            assert (Path(str(row["workspace_dir"])) / "hello.txt").exists()
    finally:
        db.close()


def test_cli_scheduler_once_dispatches_and_waits(
    settings: Settings, service: ThreadService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LOFRI_HOME", str(settings.home))
    monkeypatch.setenv("LOFRI_DB_NAME", settings.db_name)
    monkeypatch.setenv("LOFRI_LLM_PROVIDER", "scripted")
    thread_id = _thread(service, settings)

    runner = CliRunner()
    result = runner.invoke(app, ["scheduler", "--once"])
    assert result.exit_code == 0, result.output
    assert f"dispatched {thread_id}" in result.output
    assert f"{thread_id}  completed" in result.output
    assert _status(service, thread_id) == "COMPLETED"

    again = runner.invoke(app, ["scheduler", "--once"])
    assert again.exit_code == 0, again.output
    assert "nothing to dispatch" in again.output

def test_usd_cap_blocks_until_a_price_is_registered(
    service: ThreadService, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The block names the fix; registering that price must unblock the thread."""
    monkeypatch.setenv("LOFRI_HOME", str(settings.home))
    monkeypatch.setenv("LOFRI_DB_NAME", settings.db_name)
    thread_id = _thread(service, settings)
    service.update_budget(thread_id, budget_usd=0.05)
    manager = _manager(service, settings.model_copy(update={"llm_provider": "scripted"}))
    dispatch = Scheduler(service, manager, max_concurrent=2, retry_blocked_every=3)

    assert dispatch.tick() == []
    assert "cost budget cannot be enforced" in dispatch.blocked[thread_id]
    assert _status(service, thread_id) == "PENDING"
    assert dispatch.tick() == []
    assert dispatch.tick() == []

    saved = CliRunner().invoke(
        app, ["llm", "pricing", "scripted-demo", "--input", "1", "--output", "2"]
    )
    assert saved.exit_code == 0, saved.output
    assert dispatch.tick() == [thread_id]
    _settle(manager, [thread_id])
    assert _status(service, thread_id) == "COMPLETED"
    assert dispatch.blocked == {}


def _submit(
    service: ThreadService, settings: Settings, *extra: str
) -> str:
    service.ensure_project("sched", settings.workspaces_dir / "sched")
    result = CliRunner().invoke(
        app,
        ["submit", "capped", "--project", "sched", "--input", "list files forever", *extra],
    )
    assert result.exit_code == 0, result.output
    return result.output.strip().splitlines()[-1]


def _never_finishes(count: int) -> list[LLMResponse]:
    return [
        LLMResponse(
            message={
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": f"call_work_{index}",
                        "type": "function",
                        "function": {"name": "fs_list", "arguments": '{"path": "."}'},
                    }
                ],
            },
            usage=LLMUsage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
            finish_reason="tool_calls",
            latency_ms=1,
        )
        for index in range(count)
    ]


def test_submitted_step_cap_stops_a_scheduled_run(
    service: ThreadService, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`submit --max-steps 3` then walk away: no `run --max-steps` may be needed."""
    monkeypatch.setenv("LOFRI_HOME", str(settings.home))
    monkeypatch.setenv("LOFRI_DB_NAME", settings.db_name)
    thread_id = _submit(service, settings, "--max-steps", "3")
    row = service.get_thread(thread_id)
    assert row is not None and int(row["max_steps"]) == 3

    manager = RunManager(
        service,
        settings.model_copy(update={"llm_provider": "scripted"}),
        llm_factory=lambda _settings: ScriptedLLM(_never_finishes(20)),
    )
    dispatch = Scheduler(service, manager, max_concurrent=2)
    assert dispatch.tick() == [thread_id]
    _settle(manager, [thread_id])

    assert _status(service, thread_id) == "SUSPENDED"
    row = service.get_thread(thread_id)
    assert row is not None and int(row["max_steps"]) == 3
    assert len(service.list_steps(thread_id)) == 3
    reasons = [
        str(event.payload.get("reason", ""))
        for event in service.list_events(thread_id, limit=1000)
        if event.type == "thread.suspended"
    ]
    assert any("max steps reached (3)" in reason for reason in reasons), reasons


def test_submit_without_a_cap_keeps_the_planned_default(
    service: ThreadService, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LOFRI_HOME", str(settings.home))
    monkeypatch.setenv("LOFRI_DB_NAME", settings.db_name)
    thread_id = _submit(service, settings)
    row = service.get_thread(thread_id)
    assert row is not None and int(row["max_steps"]) == 0

    manager = _manager(service, settings.model_copy(update={"llm_provider": "scripted"}))
    dispatch = Scheduler(service, manager, max_concurrent=2)
    assert dispatch.tick() == [thread_id]
    _settle(manager, [thread_id])
    assert _status(service, thread_id) == "COMPLETED"
    record = manager.get(thread_id)
    assert record is not None and record.max_steps >= 12


def test_submitted_cap_survives_a_resume(
    service: ThreadService, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LOFRI_HOME", str(settings.home))
    monkeypatch.setenv("LOFRI_DB_NAME", settings.db_name)
    thread_id = _submit(service, settings, "--max-steps", "3")
    manager = RunManager(
        service,
        settings.model_copy(update={"llm_provider": "scripted"}),
        llm_factory=lambda _settings: ScriptedLLM(_never_finishes(20)),
    )
    dispatch = Scheduler(service, manager, max_concurrent=2)
    assert dispatch.tick() == [thread_id]
    _settle(manager, [thread_id])
    assert _status(service, thread_id) == "SUSPENDED"

    raised = CliRunner().invoke(app, ["resume", thread_id, "--max-steps", "6", "--no-run"])
    assert raised.exit_code == 0, raised.output
    assert dispatch.tick() == [thread_id]
    _settle(manager, [thread_id])
    assert _status(service, thread_id) == "SUSPENDED"
    assert len(service.list_steps(thread_id)) == 6
