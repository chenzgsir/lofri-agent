from __future__ import annotations

import threading
import time

from lofri.superagent.passes import PassRunner


def test_pass_runner_runs_ticks_and_stops() -> None:
    ticked = threading.Event()
    runner = PassRunner(lambda: ticked.set(), interval_s=0.05)
    runner.start()
    try:
        assert ticked.wait(2)
        assert runner.running
    finally:
        runner.stop()
    assert not runner.running
    assert runner.ticks >= 1


def test_pass_runner_survives_tick_errors() -> None:
    errors: list[Exception] = []
    calls = {"n": 0}

    def tick() -> None:
        calls["n"] += 1
        raise RuntimeError("boom")

    runner = PassRunner(tick, interval_s=0.05, on_error=errors.append)
    runner.start()
    try:
        deadline = time.monotonic() + 2
        while not errors and time.monotonic() < deadline:
            time.sleep(0.02)
    finally:
        runner.stop()
    assert errors
    assert runner.running is False
