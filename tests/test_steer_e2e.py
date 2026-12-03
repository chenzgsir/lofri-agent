from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from lofri.config import Settings
from lofri.runner.supervisor import WorkerSupervisor
from lofri.service.thread_service import ThreadService


@pytest.mark.parametrize("persisted", [False, True])
def test_steer_reaches_running_worker_thread(
    db, service: ThreadService, tmp_path: Path, persisted: bool
) -> None:
    service.ensure_project("steer-demo", tmp_path / "workspace")
    thread_id = service.create_thread(
        project_name="steer-demo",
        title="steer e2e",
        goal="wait for a steer",
    )
    settings = Settings(
        home=tmp_path / "home",
        worker_heartbeat_s=0.05,
        worker_timeout_s=10,
        lease_ttl_s=30,
        _env_file=None,
    )  # type: ignore[call-arg]
    supervisor = WorkerSupervisor(
        service,
        thread_id,
        mode="fake",
        steps=20,
        sleep_s=0.1,
        heartbeat_s=0.05,
        timeout_s=10,
        lease_ttl_s=30,
        settings=settings,
    )
    worker = threading.Thread(target=supervisor.run, name="steer-e2e")
    worker.start()
    try:
        # Barrier: only steer after the worker has actually started a step.
        deadline = time.monotonic() + 5
        started = False
        while time.monotonic() < deadline:
            events = service.list_events(thread_id)
            if any(str(event.type) == "step.started" for event in events):
                started = True
                break
            time.sleep(0.02)
        assert started
        if persisted:
            service.append_message(
                thread_id, role="user", content="please also update the docs"
            )
        supervisor.steer("please also update the docs", persisted=persisted)
        worker.join(timeout=20)
    finally:
        if worker.is_alive():
            supervisor.stop()
            worker.join(timeout=5)
    messages = service.list_messages(thread_id)
    steer_messages = [
        message
        for message in messages
        if message["role"] == "user"
        and "please also update the docs" in (message["content"] or "")
    ]
    assert len(steer_messages) == 1
