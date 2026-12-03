"""Parent-process lifecycle and completion notifications for async tool jobs."""

from __future__ import annotations

import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

from lofri.sandbox import LOCAL_WARNING, SandboxProcess
from lofri.service.async_jobs import AsyncJobService


@dataclass
class _RunningJob:
    process: SandboxProcess
    owner: str
    thread_id: str
    timeout_s: float
    env_warning: str | None
    started: float
    thread: threading.Thread | None = None


class AsyncJobManager:
    def __init__(self, service: AsyncJobService) -> None:
        self.service = service
        self._condition = threading.Condition()
        self._jobs: dict[str, _RunningJob] = {}
        self._shutdown = False

    def start(
        self,
        job: dict[str, Any],
        process: SandboxProcess,
        *,
        timeout_s: int,
        env_warning: str | None = None,
    ) -> dict[str, Any]:
        job_id = str(job["id"])
        attached = self.service.attach(
            job_id,
            owner=str(job["owner"]),
            sandbox=process.sandbox,
            pid=process.pid,
        )
        if attached["state"] != "running":
            process.stop()
            return attached
        running = _RunningJob(
            process=process,
            owner=str(job["owner"]),
            thread_id=str(job["thread_id"]),
            timeout_s=float(timeout_s),
            env_warning=env_warning,
            started=time.monotonic(),
        )
        running.thread = threading.Thread(
            target=self._monitor,
            args=(job_id, running),
            daemon=True,
            name=f"lofri-async-{job_id}",
        )
        with self._condition:
            self._jobs[job_id] = running
            running.thread.start()
        return attached

    def status(self, job_id: str, *, thread_id: str) -> dict[str, Any]:
        return self.service.get(job_id, thread_id=thread_id)

    def wait(self, job_id: str, *, thread_id: str, timeout_s: int) -> dict[str, Any]:
        timeout_s = max(1, min(int(timeout_s), 300))
        deadline = time.monotonic() + timeout_s
        with self._condition:
            while True:
                job = self.service.get(job_id, thread_id=thread_id)
                if job["state"] != "running" or self._shutdown:
                    return job
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return job
                self._condition.wait(timeout=remaining)

    def stop(self, job_id: str, *, thread_id: str, owner: str) -> dict[str, Any]:
        with self._condition:
            job = self.service.get(job_id, thread_id=thread_id)
            if job["state"] != "running":
                return job
            if job["owner"] != owner:
                raise PermissionError("async job belongs to another worker")
            running = self._jobs.get(job_id)
            if running is None:
                return job
            running.process.stop()
            deadline = time.monotonic() + 10
            while job["state"] == "running" and time.monotonic() < deadline:
                self._condition.wait(timeout=0.1)
                job = self.service.get(job_id, thread_id=thread_id)
            return job

    def shutdown(self) -> None:
        with self._condition:
            self._shutdown = True
            running = list(self._jobs.items())
            self._condition.notify_all()
        for _, job in running:
            job.process.stop()
        for job_id, job in running:
            if job.thread is not None:
                job.thread.join(timeout=10)
            with suppress(Exception):
                self.service.unknown(
                    job_id, owner=job.owner, reason="supervisor stopped before result commit"
                )
        with self._condition:
            self._jobs.clear()

    def _monitor(self, job_id: str, running: _RunningJob) -> None:
        try:
            while True:
                result = running.process.poll()
                if result is not None:
                    state = "succeeded"
                    if result.pop("stopped", False):
                        state = "stopped"
                        result["stopped"] = True
                    self._finish(job_id, running, state, result)
                    return
                if time.monotonic() - running.started >= running.timeout_s:
                    result = running.process.stop() or {
                        "ok": False,
                        "error": f"timeout after {int(running.timeout_s)}s",
                    }
                    result.pop("stopped", None)
                    result["error"] = f"timeout after {int(running.timeout_s)}s"
                    self._finish(job_id, running, "failed", result, result["error"])
                    return
                time.sleep(0.05)
        finally:
            with self._condition:
                self._jobs.pop(job_id, None)
                self._condition.notify_all()
            self.service.db.close_current()

    def _finish(
        self,
        job_id: str,
        running: _RunningJob,
        state: str,
        result: dict[str, Any],
        error: str | None = None,
    ) -> None:
        result = {"async": True, "job_id": job_id, **result}
        if running.process.sandbox == "local":
            result.setdefault("sandbox_warning", LOCAL_WARNING)
        if running.env_warning:
            result.setdefault("env_warning", running.env_warning)
        with self._condition:
            shutting_down = self._shutdown
        if shutting_down:
            self.service.unknown(
                job_id, owner=running.owner, reason="supervisor stopped before result commit"
            )
        else:
            self.service.finish(
                job_id, owner=running.owner, state=state, result=result, error=error
            )
