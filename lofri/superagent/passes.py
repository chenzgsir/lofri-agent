"""Background passes: run due Superagent effects on a fixed interval.

The server enables this loop; tests can keep it off and call a tick directly so
they stay deterministic.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any


class PassRunner:
    def __init__(
        self,
        tick: Callable[[], Any],
        *,
        interval_s: float = 1.0,
        on_error: Callable[[Exception], None] | None = None,
    ) -> None:
        self.tick = tick
        self.interval_s = max(0.05, interval_s)
        self.on_error = on_error
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.ticks = 0
        self.errors = 0

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="lofri-superagent-passes", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def run_once(self) -> Any:
        self.ticks += 1
        return self.tick()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.run_once()
            except Exception as exc:  # keep the loop alive; surface via callback
                self.errors += 1
                if self.on_error is not None:
                    self.on_error(exc)
            self._stop.wait(self.interval_s)
