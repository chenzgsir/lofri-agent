"""Resident dispatch: start PENDING threads by priority via the shared RunManager.

``ThreadService.claim`` (lease acquire + status CAS in one transaction) stays the
only authority on who runs a thread, so two dispatchers racing on the same row
are safe: one wins and the other's supervisor refuses before touching state.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from lofri.errors import ConflictError, LofriError
from lofri.server.runs import RunManager
from lofri.server.schemas import RunRequest
from lofri.service.thread_service import ThreadService

if TYPE_CHECKING:
    from lofri.service.iteration import IterationService


class Scheduler:
    def __init__(
        self,
        service: ThreadService,
        run_manager: RunManager,
        *,
        max_concurrent: int = 2,
        batch: int = 10,
        retry_blocked_every: int = 30,
        iteration: IterationService | None = None,
    ) -> None:
        self.service = service
        self.run_manager = run_manager
        self.iteration = iteration
        self.max_concurrent = max(1, max_concurrent)
        self.batch = max(1, batch)
        self.retry_blocked_every = max(1, retry_blocked_every)
        self.dispatched = 0
        self.blocked: dict[str, str] = {}
        self.iterations: list[dict[str, Any]] = []
        self._ticks = 0
        self._blocked_at: dict[str, int] = {}

    def tick(self) -> list[str]:
        self._ticks += 1
        if self.iteration is not None:
            self.iterations = self.iteration.tick()
        capacity = self.max_concurrent - self.run_manager.active_count()
        if capacity <= 0:
            return []
        started: list[str] = []
        for row in self.service.list_claimable(limit=self.batch):
            if len(started) >= capacity:
                break
            thread_id = str(row["id"])
            if thread_id in self.blocked:
                # A block is usually fixable without a restart (select an LLM,
                # install a capability), so retry slowly instead of never.
                if self._ticks - self._blocked_at[thread_id] < self.retry_blocked_every:
                    continue
                del self.blocked[thread_id]
                del self._blocked_at[thread_id]
            try:
                self.run_manager.start(thread_id, RunRequest())
            except ConflictError:
                # Lost a race, or already live in this manager: try again later.
                continue
            except LofriError as exc:
                self.blocked[thread_id] = f"{type(exc).__name__}: {exc}"
                self._blocked_at[thread_id] = self._ticks
                continue
            started.append(thread_id)
        self.dispatched += len(started)
        return started