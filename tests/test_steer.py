from __future__ import annotations

import io
import json
from pathlib import Path

from lofri.config import Settings
from lofri.runner.worker_main import ChildSession, _drain_steers
from lofri.server.runs import RunManager
from lofri.service.thread_service import ThreadService
from lofri.store.db import Database


def test_child_session_collects_steer_frames_before_response() -> None:
    stdin = io.StringIO()
    stdin.write(
        json.dumps(
            {"t": "steer", "content": "please check the docs", "persisted": True}
        )
        + "\n"
    )
    stdin.write(json.dumps({"t": "res", "id": 1, "ok": True, "result": {"ok": 1}}) + "\n")
    stdin.seek(0)
    stdout = io.StringIO()
    session = ChildSession(stdin, stdout)
    result = session.call("bootstrap")
    assert result == {"ok": 1}
    assert session.take_steers() == [("please check the docs", True)]
    assert session.take_steers() == []


def test_drain_steers_only_persists_new_messages() -> None:
    stdin = io.StringIO(
        json.dumps({"t": "res", "id": 1, "ok": True, "result": {}}) + "\n"
    )
    stdout = io.StringIO()
    session = ChildSession(stdin, stdout)
    session._steers = [("new message", False), ("saved message", True)]
    messages: list[dict[str, str]] = []

    _drain_steers(session, messages)

    requests = [json.loads(line) for line in stdout.getvalue().splitlines()]
    assert requests == [
        {
            "t": "req",
            "id": 1,
            "method": "message.append",
            "params": {"role": "user", "content": "new message"},
        }
    ]
    assert messages == [
        {"role": "user", "content": "new message"},
        {"role": "user", "content": "saved message"},
    ]

def test_run_manager_steer_is_false_without_live_run(
    db: Database, service: ThreadService, tmp_path: Path
) -> None:
    settings = Settings(
        home=tmp_path / "home", db_name="runs.db", _env_file=None
    )  # type: ignore[call-arg]
    manager = RunManager(service, settings)
    assert manager.steer("missing-thread", "hello") is False
