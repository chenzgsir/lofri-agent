from __future__ import annotations

import io
import json
from pathlib import Path

from lofri.config import Settings
from lofri.runner.worker_main import ChildSession
from lofri.server.runs import RunManager
from lofri.service.thread_service import ThreadService
from lofri.store.db import Database


def test_child_session_collects_steer_frames_before_response() -> None:
    stdin = io.StringIO()
    stdin.write(json.dumps({"t": "steer", "content": "please check the docs"}) + "\n")
    stdin.write(json.dumps({"t": "res", "id": 1, "ok": True, "result": {"ok": 1}}) + "\n")
    stdin.seek(0)
    stdout = io.StringIO()
    session = ChildSession(stdin, stdout)
    result = session.call("bootstrap")
    assert result == {"ok": 1}
    assert session.take_steers() == ["please check the docs"]
    assert session.take_steers() == []


def test_run_manager_steer_is_false_without_live_run(
    db: Database, service: ThreadService, tmp_path: Path
) -> None:
    settings = Settings(
        home=tmp_path / "home", db_name="runs.db", _env_file=None
    )  # type: ignore[call-arg]
    manager = RunManager(service, settings)
    assert manager.steer("missing-thread", "hello") is False
