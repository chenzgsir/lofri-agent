"""Fake runner: exercises the durable loop without calling a model.

It plays back a deterministic 3-step script (llm → tool write → llm) and can
simulate a hard crash at a chosen step so recovery behaviour is testable.
"""

from __future__ import annotations

import time

from lofri.errors import ConflictError, NotFoundError, SimulatedCrash
from lofri.ids import new_id
from lofri.service.state_machine import TERMINAL
from lofri.service.thread_service import ThreadService

ARTIFACT_NAME = "hello.txt"
ARTIFACT_BODY = "written by lofri fake runner\n"


class FakeRunner:
    def __init__(
        self,
        service: ThreadService,
        thread_id: str,
        *,
        owner: str | None = None,
        ttl_s: float = 30,
        sleep_s: float = 0.0,
    ) -> None:
        self.service = service
        self.thread_id = thread_id
        self.owner = owner or new_id("run")
        self.ttl_s = ttl_s
        self.sleep_s = sleep_s

    def run(self, *, steps: int = 3, crash_after: int | None = None) -> str:
        thread = self.service.get_thread(self.thread_id)
        if thread is None:
            raise NotFoundError(f"thread not found: {self.thread_id}")
        status = str(thread["status"])
        if status in TERMINAL:
            raise ConflictError(f"thread is already {status}")
        if status == "RUNNING":
            raise ConflictError("thread is RUNNING; run `lofri recover --force` first")
        if status != "PENDING":
            raise ConflictError(f"thread is {status}; only PENDING can be run")

        if not self.service.claim(self.thread_id, self.owner, ttl_s=self.ttl_s):
            raise ConflictError("another worker holds the lease")

        start = self.service.last_finished_step(self.thread_id) + 1
        for step_no in range(start, steps + 1):
            phase = "tool" if step_no == 2 else "llm"
            step_id, attempt = self.service.begin_step(self.thread_id, step_no, phase=phase)
            if crash_after == step_no:
                raise SimulatedCrash(f"simulated crash at step {step_no} (attempt {attempt})")
            if step_no == 2:
                self.service.write_artifact(
                    self.thread_id, step_id, ARTIFACT_NAME, ARTIFACT_BODY
                )
            self.service.finish_step(
                self.thread_id,
                step_no,
                attempt,
                output={"snapshot": f"step-{step_no}", "phase": phase},
            )
            if self.sleep_s:
                time.sleep(self.sleep_s)

        return self.service.complete(
            self.thread_id,
            summary=f"fake run completed {steps} steps",
        )
