"""Lease-fenced lifecycle for durable asynchronous tool jobs."""

from __future__ import annotations

import json
from typing import Any

from lofri.errors import ConflictError, NotFoundError
from lofri.events.models import EventType
from lofri.store import repo_async_jobs, repo_events, repo_leases, repo_threads, repo_tool_calls
from lofri.store.db import Database
from lofri.timeutil import utcnow_iso


class AsyncJobService:
    def __init__(self, db: Database) -> None:
        self.db = db

    def start(
        self,
        thread_id: str,
        args: dict[str, Any],
        *,
        owner: str,
        step_id: str | None = None,
        risk: str = "exec",
    ) -> dict[str, Any]:
        now = utcnow_iso()
        with self.db.transaction() as conn:
            if not repo_leases.owned(
                conn, resource=repo_leases.thread_resource(thread_id), owner=owner, now=now
            ):
                raise ConflictError("thread lease is not owned by this worker")
            thread = repo_threads.get_thread(conn, thread_id)
            if thread is None:
                raise NotFoundError(f"thread not found: {thread_id}")
            if thread["status"] != "RUNNING":
                raise ConflictError(f"thread {thread_id} is {thread['status']}, expected RUNNING")
            tool_call_id = repo_tool_calls.create_tool_call(
                conn,
                thread_id=thread_id,
                step_id=step_id,
                tool_name="shell_exec",
                args=args,
                status="running",
                risk=risk,
                started_at=now,
                now=now,
            )
            job_id = repo_async_jobs.create_job(
                conn,
                thread_id=thread_id,
                tool_call_id=tool_call_id,
                owner=owner,
                tool_name="shell_exec",
                args=args,
                now=now,
            )
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.TOOL_CALL_PROPOSED,
                actor="supervisor",
                step_id=step_id,
                payload={"tool": "shell_exec", "risk": risk, "async_job_id": job_id},
                now=now,
            )
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.TOOL_JOB_STARTED,
                actor="supervisor",
                step_id=step_id,
                payload={"job_id": job_id, "tool_call_id": tool_call_id},
                now=now,
            )
        return self.get(job_id, thread_id=thread_id)

    def attach(self, job_id: str, *, owner: str, sandbox: str, pid: int) -> dict[str, Any]:
        with self.db.transaction() as conn:
            job = repo_async_jobs.get_job(conn, job_id)
            if job is None:
                raise NotFoundError(f"async job not found: {job_id}")
            if job["owner"] != owner:
                raise ConflictError("async job belongs to another worker")
            if job["state"] != "running":
                return self._decode(job)
            if not self._owned_running(conn, str(job["thread_id"]), owner):
                self._unknown(conn, job, "lease lost before job process attached")
                return self._decode(repo_async_jobs.get_job(conn, job_id))
            repo_async_jobs.mark_started(conn, job_id, sandbox=sandbox, pid=pid)
            return self._decode(repo_async_jobs.get_job(conn, job_id))

    def fail_start(self, job_id: str, *, owner: str, error: str) -> dict[str, Any]:
        result = {"ok": False, "error": error, "async": True}
        return self.finish(job_id, owner=owner, state="failed", result=result, error=error)

    def finish(
        self,
        job_id: str,
        *,
        owner: str,
        state: str,
        result: dict[str, Any],
        error: str | None = None,
    ) -> dict[str, Any]:
        if state not in {"succeeded", "failed", "stopped"}:
            raise ValueError(f"invalid terminal async job state: {state}")
        now = utcnow_iso()
        with self.db.transaction() as conn:
            job = repo_async_jobs.get_job(conn, job_id)
            if job is None:
                raise NotFoundError(f"async job not found: {job_id}")
            if job["owner"] != owner:
                raise ConflictError("async job belongs to another worker")
            if job["state"] != "running":
                return self._decode(job)
            thread_id = str(job["thread_id"])
            if not self._owned_running(conn, thread_id, owner):
                self._unknown(conn, job, "lease lost before async job result commit")
                return self._decode(repo_async_jobs.get_job(conn, job_id))
            repo_async_jobs.finish_job(
                conn, job_id, state=state, result=result, error=error, now=now
            )
            repo_tool_calls.set_status(
                conn,
                str(job["tool_call_id"]),
                "succeeded",
                result=result,
                error=error,
                now=now,
            )
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.TOOL_JOB_COMPLETED,
                actor="supervisor",
                payload={"job_id": job_id, "state": state, "ok": result.get("ok", False)},
                now=now,
            )
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.TOOL_CALL_RESULT,
                actor="supervisor",
                payload={
                    "tool": "shell_exec",
                    "ok": result.get("ok", False),
                    "async_job_id": job_id,
                },
                now=now,
            )
            return self._decode(repo_async_jobs.get_job(conn, job_id))

    def unknown(self, job_id: str, *, owner: str, reason: str) -> dict[str, Any]:
        with self.db.transaction() as conn:
            job = repo_async_jobs.get_job(conn, job_id)
            if job is None:
                raise NotFoundError(f"async job not found: {job_id}")
            if job["owner"] != owner:
                raise ConflictError("async job belongs to another worker")
            if job["state"] == "running":
                self._unknown(conn, job, reason)
            return self._decode(repo_async_jobs.get_job(conn, job_id))

    def get(self, job_id: str, *, thread_id: str | None = None) -> dict[str, Any]:
        with self.db.transaction() as conn:
            job = (
                repo_async_jobs.get_for_thread(conn, job_id, thread_id)
                if thread_id is not None
                else repo_async_jobs.get_job(conn, job_id)
            )
        if job is None:
            raise NotFoundError(f"async job not found: {job_id}")
        return self._decode(job)

    def list(self, thread_id: str) -> list[dict[str, Any]]:
        with self.db.transaction() as conn:
            rows = repo_async_jobs.list_for_thread(conn, thread_id)
        return [self._decode(row) for row in rows]

    def _owned_running(self, conn: Any, thread_id: str, owner: str) -> bool:
        thread = repo_threads.get_thread(conn, thread_id)
        return bool(
            thread is not None
            and thread["status"] == "RUNNING"
            and repo_leases.owned(
                conn, resource=repo_leases.thread_resource(thread_id), owner=owner
            )
        )

    def _unknown(self, conn: Any, job: Any, reason: str) -> None:
        now = utcnow_iso()
        repo_async_jobs.finish_job(conn, str(job["id"]), state="unknown", error=reason, now=now)
        repo_tool_calls.set_status(
            conn, str(job["tool_call_id"]), "unknown", error=reason, now=now
        )
        repo_events.append_event(
            conn,
            thread_id=str(job["thread_id"]),
            type=EventType.TOOL_JOB_UNKNOWN,
            actor="supervisor",
            payload={"job_id": str(job["id"]), "reason": reason},
            now=now,
        )

    @staticmethod
    def _decode(row: Any) -> dict[str, Any]:
        item = dict(row)
        raw = item.pop("args_json", "{}")
        item["args"] = json.loads(raw or "{}")
        raw_result = item.pop("result_json", None)
        item["result"] = json.loads(raw_result) if raw_result else None
        return item
