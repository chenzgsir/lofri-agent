from __future__ import annotations

import threading
import time

import pytest
from typer.testing import CliRunner

from lofri.cli import app
from lofri.config import Settings
from lofri.runner.supervisor import WorkerSupervisor
from lofri.service.thread_service import ThreadService


def _cli_env(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    monkeypatch.setenv("LOFRI_HOME", str(settings.home))
    monkeypatch.setenv("LOFRI_DB_NAME", settings.db_name)


def _thread(service: ThreadService, settings: Settings) -> str:
    service.ensure_project("follow", settings.workspaces_dir / "follow")
    return service.create_thread(
        project_name="follow", title="follow", goal="stream me"
    )


def _supervisor(service: ThreadService, thread_id: str) -> WorkerSupervisor:
    return WorkerSupervisor(
        service,
        thread_id,
        mode="fake",
        steps=3,
        heartbeat_s=0.2,
        timeout_s=30.0,
        lease_ttl_s=30.0,
    )


def test_follow_replays_history_then_exits_on_terminal(
    service: ThreadService, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _cli_env(monkeypatch, settings)
    thread_id = _thread(service, settings)
    assert _supervisor(service, thread_id).run() == "COMPLETED"

    result = CliRunner().invoke(app, ["follow", thread_id])
    assert result.exit_code == 0, result.output
    assert "step.started" in result.output
    assert "worker.started" in result.output
    assert result.output.rstrip().endswith(f"{thread_id}  COMPLETED")
    seqs = [
        int(line.split("]")[0].strip(" ["))
        for line in result.output.splitlines()
        if line.startswith("  [")
    ]
    assert seqs == sorted(seqs)
    assert len(seqs) == len(set(seqs))


def test_follow_after_seq_skips_earlier_events(
    service: ThreadService, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _cli_env(monkeypatch, settings)
    thread_id = _thread(service, settings)
    assert _supervisor(service, thread_id).run() == "COMPLETED"
    total = len(service.list_events(thread_id, limit=1000))

    result = CliRunner().invoke(app, ["follow", thread_id, "--after-seq", "3"])
    assert result.exit_code == 0, result.output
    assert "from seq 3" in result.output
    seqs = [
        int(line.split("]")[0].strip(" ["))
        for line in result.output.splitlines()
        if line.startswith("  [")
    ]
    assert seqs and min(seqs) == 4
    assert len(seqs) == total - 3


def test_follow_missing_thread_is_clean_error(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _cli_env(monkeypatch, settings)
    result = CliRunner().invoke(app, ["follow", "th_ghost"])
    assert result.exit_code == 2
    assert "error: thread not found: th_ghost" in result.output
    assert "Traceback" not in result.output


def test_follow_streams_a_live_run(
    service: ThreadService, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _cli_env(monkeypatch, settings)
    thread_id = _thread(service, settings)
    worker = threading.Thread(
        target=lambda: _supervisor(service, thread_id).run(), daemon=True
    )
    worker.start()
    try:
        result = CliRunner().invoke(app, ["follow", thread_id, "--interval", "0.05"])
    finally:
        worker.join(timeout=30)
    assert result.exit_code == 0, result.output
    assert "step.started" in result.output
    assert result.output.rstrip().endswith(f"{thread_id}  COMPLETED")
    assert service.get_thread(thread_id)["status"] == "COMPLETED"


def test_follow_announces_parked_state_with_resume_hint(
    service: ThreadService, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _cli_env(monkeypatch, settings)
    thread_id = _thread(service, settings)

    def _park_then_finish() -> None:
        service.claim(thread_id, "run_follow_test", ttl_s=30)
        service.append_event(thread_id, "step.started", payload={"step_no": 1})
        service.suspend(thread_id, "token budget exhausted", actor="supervisor")
        time.sleep(0.6)
        service.resume(thread_id, budget_tokens=500_000)
        service.claim(thread_id, "run_follow_test", ttl_s=30)
        service.complete(thread_id, summary="done after top-up")

    worker = threading.Thread(target=_park_then_finish, daemon=True)
    worker.start()
    try:
        result = CliRunner().invoke(app, ["follow", thread_id, "--interval", "0.05"])
    finally:
        worker.join(timeout=30)
    assert result.exit_code == 0, result.output
    assert "-- SUSPENDED" in result.output
    assert f"lofri resume {thread_id} --budget-tokens N" in result.output
    assert result.output.rstrip().endswith(f"{thread_id}  COMPLETED")


def test_follow_width_truncates_payload(
    service: ThreadService, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _cli_env(monkeypatch, settings)
    thread_id = _thread(service, settings)
    service.append_event(thread_id, "note", payload={"text": "x" * 400})
    service.claim(thread_id, "run_follow_width", ttl_s=30)
    service.complete(thread_id, summary="done")

    result = CliRunner().invoke(app, ["follow", thread_id, "--width", "20"])
    assert result.exit_code == 0, result.output
    assert "…" in result.output
    assert "x" * 400 not in result.output


def test_follow_does_not_exit_while_thread_is_parked(
    service: ThreadService, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A parked thread is not terminal: follow keeps waiting, like the SSE stream."""
    _cli_env(monkeypatch, settings)
    thread_id = _thread(service, settings)
    service.claim(thread_id, "run_follow_parked", ttl_s=30)
    service.suspend(thread_id, "budget", actor="supervisor")

    finished = threading.Event()
    outcome: dict[str, object] = {}

    def _follow() -> None:
        outcome["result"] = CliRunner().invoke(
            app, ["follow", thread_id, "--interval", "0.05"]
        )
        finished.set()

    watcher = threading.Thread(target=_follow, daemon=True)
    watcher.start()
    try:
        assert not finished.wait(timeout=0.6)
        service.resume(thread_id, budget_tokens=500_000)
        service.claim(thread_id, "run_follow_parked", ttl_s=30)
        service.complete(thread_id, summary="done")
        assert finished.wait(timeout=15)
    finally:
        watcher.join(timeout=15)
    result = outcome["result"]
    assert result.exit_code == 0, result.output
    assert result.output.rstrip().endswith(f"{thread_id}  COMPLETED")