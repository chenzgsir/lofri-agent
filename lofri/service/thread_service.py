"""Thread service: transactional commands over repositories + state machine."""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import subprocess
from contextlib import nullcontext
from datetime import timedelta
from pathlib import Path
from typing import Any

from lofri.config import Settings
from lofri.errors import ConflictError, LeaseLost, NotFoundError
from lofri.events.models import Event, EventType
from lofri.ids import new_id
from lofri.llm.registry import usage_usd
from lofri.service.policy import ToolDecision, evaluate
from lofri.store import (
    repo_approvals,
    repo_artifacts,
    repo_events,
    repo_leases,
    repo_messages,
    repo_projects,
    repo_steps,
    repo_threads,
    repo_tool_calls,
    repo_usage,
    repo_webhooks,
)
from lofri.store.db import Database
from lofri.timeutil import to_iso, utcnow, utcnow_iso


class ThreadService:
    def __init__(
        self, db: Database, *, max_attempts: int = 3, home: Path | None = None
    ) -> None:
        self.db = db
        self.max_attempts = max_attempts
        self.home = home

    def _require_lease_owner(
        self,
        conn: sqlite3.Connection,
        thread_id: str,
        owner: str | None,
        *,
        allow_released: bool = False,
    ) -> None:
        if owner is None:
            return
        thread = repo_threads.get_thread(conn, thread_id)
        if thread is None:
            raise NotFoundError(f"thread not found: {thread_id}")
        if allow_released and thread["status"] in {
            "COMPLETED",
            "FAILED",
            "CANCELLED",
            "SUSPENDED",
            "WAITING_APPROVAL",
            "WAITING_INPUT",
        }:
            return
        if not repo_leases.owned(
            conn, resource=repo_leases.thread_resource(thread_id), owner=owner
        ):
            raise LeaseLost(f"thread {thread_id} is no longer owned by {owner}")

    # ---------------------------------------------------------------- projects
    def create_project(self, name: str, workspace_dir: str | Path) -> str:
        workspace = Path(workspace_dir).expanduser().resolve()
        with self.db.transaction() as conn:
            if repo_projects.get_project_by_name(conn, name) is not None:
                raise ConflictError(f"project already exists: {name}")
            workspace.mkdir(parents=True, exist_ok=True)
            return repo_projects.create_project(conn, name=name, workspace_dir=str(workspace))

    def ensure_project(self, name: str, workspace_dir: str | Path) -> str:
        existing = self.get_project_by_name(name)
        if existing is not None:
            return str(existing["id"])
        return self.create_project(name, workspace_dir)

    def get_project_by_name(self, name: str) -> sqlite3.Row | None:
        return repo_projects.get_project_by_name(self.db.conn, name)

    def list_projects(self) -> list[sqlite3.Row]:
        return repo_projects.list_projects(self.db.conn)

    # ----------------------------------------------------------------- threads
    def create_thread(
        self,
        *,
        project_name: str,
        title: str,
        goal: str,
        priority: int = 1,
        budget_tokens: int = 200_000,
        budget_usd: float = 0.0,
        max_wall_seconds: int = 1800,
        max_steps: int = 0,
        isolate_workspace: bool = False,
    ) -> str:
        project = self.get_project_by_name(project_name)
        if project is None:
            raise NotFoundError(f"project not found: {project_name}")
        thread_id = new_id("th")
        workspace_dir: str | None = None
        if isolate_workspace:
            workspace_dir = self._create_isolated_workspace(
                thread_id, Path(str(project["workspace_dir"]))
            )
        with self.db.transaction() as conn:
            repo_threads.create_thread(
                conn,
                project_id=str(project["id"]),
                title=title,
                input_json=json.dumps({"goal": goal}, ensure_ascii=False),
                priority=priority,
                budget_tokens=budget_tokens,
                budget_usd=budget_usd,
                max_wall_seconds=max_wall_seconds,
                max_steps=max_steps,
                workspace_dir=workspace_dir,
                thread_id=thread_id,
            )
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.THREAD_CREATED,
                actor="user",
                payload={"title": title, "project": project_name},
            )
            repo_messages.append_message(
                conn,
                thread_id=thread_id,
                role="user",
                content=goal,
            )
        return thread_id

    def _create_isolated_workspace(self, thread_id: str, base: Path) -> str:
        base = base.resolve()
        target = (base.parent / ".lofri-threads" / thread_id).resolve()
        if target.exists():
            raise ConflictError(f"thread workspace already exists: {target}")
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            top = subprocess.run(
                ["git", "-C", str(base), "rev-parse", "--show-toplevel"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            is_repo = top.returncode == 0 and Path(top.stdout.strip()).resolve() == base
            if is_repo:
                created = subprocess.run(
                    [
                        "git",
                        "-C",
                        str(base),
                        "worktree",
                        "add",
                        "--detach",
                        str(target),
                        "HEAD",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                if created.returncode == 0:
                    return str(target)
        except (OSError, subprocess.SubprocessError):
            pass
        if base.exists():
            shutil.copytree(
                base,
                target,
                ignore=shutil.ignore_patterns(
                    ".git",
                    ".venv",
                    "node_modules",
                    "__pycache__",
                    ".pytest_cache",
                    ".ruff_cache",
                    ".mypy_cache",
                ),
            )
        else:
            target.mkdir(parents=True, exist_ok=True)
        return str(target)


    def set_thread_env(self, thread_id: str, env_dir: str) -> None:
        with self.db.transaction() as conn:
            repo_threads.update_env_dir(conn, thread_id, env_dir)

    def get_thread(self, thread_id: str) -> sqlite3.Row | None:
        return repo_threads.get_thread_with_project(self.db.conn, thread_id)

    def list_threads(
        self,
        *,
        status: str | None = None,
        project_id: str | None = None,
        limit: int = 50,
    ) -> list[sqlite3.Row]:
        return repo_threads.list_threads(
            self.db.conn, status=status, project_id=project_id, limit=limit
        )

    def list_claimable(self, *, limit: int = 10) -> list[sqlite3.Row]:
        return repo_threads.list_claimable(self.db.conn, limit=limit)

    def last_finished_step(self, thread_id: str) -> int:
        return repo_steps.last_finished_step(self.db.conn, thread_id)

    def list_steps(self, thread_id: str) -> list[sqlite3.Row]:
        return repo_steps.list_steps(self.db.conn, thread_id)

    def list_events(self, thread_id: str, *, after_seq: int = 0, limit: int = 200) -> list[Event]:
        return repo_events.list_events(
            self.db.conn, thread_id=thread_id, after_seq=after_seq, limit=limit
        )

    def list_artifacts(self, thread_id: str) -> list[sqlite3.Row]:
        return repo_artifacts.list_artifacts(self.db.conn, thread_id)

    def get_artifact(self, artifact_id: str) -> sqlite3.Row | None:
        return repo_artifacts.get_artifact(self.db.conn, artifact_id)

    # ---------------------------------------------------------------- lifecycle
    def claim(self, thread_id: str, owner: str, *, ttl_s: float = 30) -> bool:
        """PENDING -> RUNNING with a lease. Returns False if another live owner holds it."""
        with self.db.transaction() as conn:
            thread = repo_threads.get_thread(conn, thread_id)
            if thread is None:
                raise NotFoundError(f"thread not found: {thread_id}")
            if thread["status"] != "PENDING":
                raise ConflictError(f"thread {thread_id} is {thread['status']}, expected PENDING")
            resource = repo_leases.thread_resource(thread_id)
            if not repo_leases.try_acquire(
                conn, resource=resource, owner=owner, ttl_s=ttl_s, run_id=owner
            ):
                return False
            attempt = int(thread["attempt"]) + 1
            ok = repo_threads.update_status_cas(
                conn,
                thread_id,
                "PENDING",
                "RUNNING",
                set_started=True,
                attempt=attempt,
            )
            if not ok:
                raise ConflictError(f"thread {thread_id} changed while claiming")
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.SCHEDULER_CLAIMED,
                actor="scheduler",
                payload={"owner": owner, "attempt": attempt},
            )
        return True

    def heartbeat(self, thread_id: str, owner: str, *, ttl_s: float = 30) -> bool:
        return repo_leases.heartbeat(
            self.db.conn,
            resource=repo_leases.thread_resource(thread_id),
            owner=owner,
            ttl_s=ttl_s,
        )

    def begin_step(
        self, thread_id: str, step_no: int, *, phase: str = "llm", owner: str | None = None
    ) -> tuple[str, int]:
        with self.db.transaction() as conn:
            self._require_lease_owner(conn, thread_id, owner)
            thread = repo_threads.get_thread(conn, thread_id)
            if thread is None:
                raise NotFoundError(f"thread not found: {thread_id}")
            if thread["status"] != "RUNNING":
                raise ConflictError(f"thread {thread_id} is {thread['status']}, expected RUNNING")
            attempt = int(thread["attempt"])
            step_id = repo_steps.begin_step(
                conn,
                thread_id=thread_id,
                step_no=step_no,
                attempt=attempt,
                phase=phase,
            )
            repo_threads.set_last_step(conn, thread_id, step_no)
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.STEP_STARTED,
                actor="worker",
                step_id=step_id,
                payload={"step_no": step_no, "attempt": attempt, "phase": phase},
            )
            return step_id, attempt

    def finish_step(
        self,
        thread_id: str,
        step_no: int,
        attempt: int,
        *,
        status: str = "succeeded",
        output: dict[str, Any] | None = None,
        owner: str | None = None,
    ) -> None:
        with self.db.transaction() as conn:
            self._require_lease_owner(conn, thread_id, owner)
            output_json = json.dumps(output, ensure_ascii=False) if output is not None else None
            step_id_row = conn.execute(
                "SELECT id FROM steps WHERE thread_id = ? AND step_no = ? AND attempt = ?",
                (thread_id, step_no, attempt),
            ).fetchone()
            if step_id_row is None:
                raise NotFoundError(f"step {step_no} attempt {attempt} not found")
            step_id = str(step_id_row["id"])
            repo_steps.finish_step(
                conn,
                thread_id=thread_id,
                step_no=step_no,
                attempt=attempt,
                status=status,
                output_json=output_json,
            )
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.STEP_FINISHED,
                actor="worker",
                step_id=step_id,
                payload={"step_no": step_no, "attempt": attempt, "status": status},
            )

    def write_artifact(
        self,
        thread_id: str,
        step_id: str | None,
        name: str,
        content: str,
        *,
        owner: str | None = None,
    ) -> str:
        """Write a file into the project workspace and record it (I/O outside the tx)."""
        return self.write_artifact_bytes_at(
            thread_id, step_id, name, content.encode("utf-8"), owner=owner
        )

    def write_artifact_bytes_at(
        self,
        thread_id: str,
        step_id: str | None,
        relative_path: str,
        data: bytes,
        *,
        owner: str | None = None,
    ) -> str:
        """Write bytes at a workspace-relative path and record the artifact."""
        with self.db.transaction() as conn:
            self._require_lease_owner(conn, thread_id, owner)
        thread = self.get_thread(thread_id)
        if thread is None:
            raise NotFoundError(f"thread not found: {thread_id}")
        workspace = Path(str(thread["workspace_dir"])).resolve()
        workspace.mkdir(parents=True, exist_ok=True)
        target = (workspace / relative_path).resolve()
        if workspace not in target.parents and target != workspace:
            raise ConflictError(f"artifact escapes workspace: {relative_path}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        rel_path = target.relative_to(workspace).as_posix()
        with self.db.transaction() as conn:
            self._require_lease_owner(conn, thread_id, owner)
            artifact_id = repo_artifacts.insert_artifact(
                conn,
                thread_id=thread_id,
                step_id=step_id,
                kind="file",
                name=target.name,
                rel_path=rel_path,
                content=data,
            )
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.ARTIFACT_CREATED,
                actor="worker",
                step_id=step_id,
                payload={"name": target.name, "path": rel_path, "size": len(data)},
            )
            return artifact_id

    def transition(
        self,
        thread_id: str,
        trigger: str,
        *,
        actor: str = "system",
        extra: dict[str, Any] | None = None,
        _conn: sqlite3.Connection | None = None,
        owner: str | None = None,
    ) -> str:
        from lofri.service.state_machine import next_status

        transaction = self.db.transaction() if _conn is None else nullcontext(_conn)
        with transaction as conn:
            self._require_lease_owner(conn, thread_id, owner)
            thread = repo_threads.get_thread(conn, thread_id)
            if thread is None:
                raise NotFoundError(f"thread not found: {thread_id}")
            current = str(thread["status"])
            target = next_status(current, trigger)
            set_ended = target in {"COMPLETED", "FAILED", "CANCELLED"}
            ok = repo_threads.update_status_cas(
                conn,
                thread_id,
                current,
                target,
                error=(extra or {}).get("error") if target == "FAILED" else None,
                set_ended=set_ended,
                clear_ended=current == "COMPLETED" and target == "PENDING",
            )
            if not ok:
                raise ConflictError(f"thread {thread_id} changed concurrently")
            payload: dict[str, Any] = {"from": current, "to": target, "trigger": trigger}
            payload.update(extra or {})
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.THREAD_STATUS_CHANGED,
                actor=actor,
                payload=payload,
            )
            if target == "COMPLETED":
                repo_threads.set_summary(
                    conn, thread_id, str((extra or {}).get("summary") or "")
                )
            if current == "WAITING_APPROVAL" and target != "WAITING_APPROVAL":
                self._withdraw_pending_approvals(
                    conn, thread_id, reason=f"thread {target.lower()}", actor=actor
                )
            if set_ended or target == "SUSPENDED":
                repo_leases.release(
                    conn, repo_leases.thread_resource(thread_id), owner=owner
                )
        return target

    def _withdraw_pending_approvals(
        self,
        conn: sqlite3.Connection,
        thread_id: str,
        *,
        reason: str,
        actor: str,
    ) -> None:
        """A thread that left WAITING_APPROVAL can no longer be approved."""
        expired = repo_approvals.expire_pending(conn, thread_id, reason=reason)
        if not expired:
            return
        repo_tool_calls.cancel_awaiting(conn, thread_id, error=reason)
        for row in expired:
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.APPROVAL_EXPIRED,
                actor=actor,
                payload={"approval_id": str(row["id"]), "reason": reason},
            )


    def complete(
        self,
        thread_id: str,
        *,
        actor: str = "worker",
        summary: str = "",
        owner: str | None = None,
    ) -> str:
        target = self.transition(
            thread_id, "complete", actor=actor, extra={"summary": summary}, owner=owner
        )
        with self.db.transaction() as conn:
            self._require_lease_owner(conn, thread_id, owner, allow_released=True)
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.THREAD_COMPLETED,
                actor=actor,
                payload={"summary": summary},
            )
        return target

    def interrupt_steps(
        self,
        thread_id: str,
        *,
        reason: str,
        actor: str = "supervisor",
        owner: str | None = None,
    ) -> list[int]:
        """Close in-flight steps when a run ends with no chance of replay."""
        with self.db.transaction() as conn:
            self._require_lease_owner(conn, thread_id, owner)
            interrupted = repo_steps.interrupt_running(conn, thread_id)
            if interrupted:
                repo_events.append_event(
                    conn,
                    thread_id=thread_id,
                    type=EventType.STEP_INTERRUPTED,
                    actor=actor,
                    payload={"steps": interrupted, "reason": reason},
                )
            return interrupted

    def fail(
        self, thread_id: str, error: str, *, actor: str = "worker", owner: str | None = None
    ) -> str:
        target = self.transition(
            thread_id, "fail", actor=actor, extra={"error": error}, owner=owner
        )
        with self.db.transaction() as conn:
            self._require_lease_owner(conn, thread_id, owner, allow_released=True)
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.THREAD_FAILED,
                actor=actor,
                payload={"error": error},
            )
        return target

    def suspend(
        self,
        thread_id: str,
        reason: str,
        *,
        actor: str = "worker",
        owner: str | None = None,
    ) -> str:
        """Park a running thread for later resume instead of failing it."""
        target = self.transition(
            thread_id,
            "suspend",
            actor=actor,
            extra={"summary": reason},
            owner=owner,
        )
        with self.db.transaction() as conn:
            self._require_lease_owner(conn, thread_id, owner, allow_released=True)
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.THREAD_SUSPENDED,
                actor=actor,
                payload={"reason": reason},
            )
        return target

    def suspend_transient_llm_failure(
        self,
        thread_id: str,
        *,
        owner: str,
        reason: str,
        event_payload: dict[str, Any],
        exit_code: int | None,
    ) -> str:
        with self.db.transaction() as conn:
            thread = repo_threads.get_thread(conn, thread_id)
            if thread is None:
                raise NotFoundError(f"thread not found: {thread_id}")
            if str(thread["status"]) != "RUNNING":
                raise ConflictError(
                    f"thread {thread_id} is {thread['status']}, expected RUNNING"
                )
            self._require_lease_owner(conn, thread_id, owner)
            interrupted = repo_steps.interrupt_running(conn, thread_id)
            if interrupted:
                repo_events.append_event(
                    conn,
                    thread_id=thread_id,
                    type=EventType.STEP_INTERRUPTED,
                    actor="supervisor",
                    payload={"steps": interrupted, "reason": "llm_transient_exhausted"},
                )
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.LLM_ERROR,
                actor="supervisor",
                payload=event_payload,
            )
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.WORKER_EXITED,
                actor="supervisor",
                payload={
                    **event_payload,
                    "exit_code": exit_code,
                    "reason": "llm_transient_exhausted",
                },
            )
            target = self.transition(
                thread_id,
                "suspend",
                actor="supervisor",
                extra={"summary": reason},
                _conn=conn,
                owner=owner,
            )
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.THREAD_SUSPENDED,
                actor="supervisor",
                payload={"reason": reason},
            )
            return target

    def recover(self, *, force: bool = False) -> list[str]:
        from lofri.scheduler.recovery import recover

        return recover(self.db, force=force, max_attempts=self.max_attempts)

    def update_budget(
        self,
        thread_id: str,
        *,
        budget_tokens: int | None = None,
        budget_usd: float | None = None,
        max_wall_seconds: int | None = None,
        max_steps: int | None = None,
        actor: str = "user",
        owner: str | None = None,
    ) -> dict[str, Any]:
        """Raise a thread's caps; the spend already recorded is never reset."""
        with self.db.transaction() as conn:
            self._require_lease_owner(conn, thread_id, owner)
            thread = repo_threads.get_thread(conn, thread_id)
            if thread is None:
                raise NotFoundError(f"thread not found: {thread_id}")
            changed = repo_threads.update_budget(
                conn,
                thread_id,
                budget_tokens=budget_tokens,
                budget_usd=budget_usd,
                max_wall_seconds=max_wall_seconds,
                max_steps=max_steps,
            )
            if not changed:
                raise ConflictError("no budget field to update")
            updated = repo_threads.get_thread(conn, thread_id)
            assert updated is not None
            payload = {
                "budget_tokens": int(updated["budget_tokens"]),
                "budget_usd": float(updated["budget_usd"]),
                "max_wall_seconds": int(updated["max_wall_seconds"]),
                "max_steps": int(updated["max_steps"]),
                "used_tokens": int(updated["used_tokens"]),
                "used_usd": float(updated["used_usd"]),
            }
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.BUDGET_UPDATED,
                actor=actor,
                payload=payload,
            )
            return payload

    def resume(
        self,
        thread_id: str,
        *,
        budget_tokens: int | None = None,
        budget_usd: float | None = None,
        max_wall_seconds: int | None = None,
        max_steps: int | None = None,
        actor: str = "user",
    ) -> str:
        """Requeue a SUSPENDED thread, requiring headroom above what it spent."""
        if any(
            value is not None
            for value in (budget_tokens, budget_usd, max_wall_seconds, max_steps)
        ):
            self.update_budget(
                thread_id,
                budget_tokens=budget_tokens,
                budget_usd=budget_usd,
                max_wall_seconds=max_wall_seconds,
                max_steps=max_steps,
                actor=actor,
            )
        thread = self.get_thread(thread_id)
        if thread is None:
            raise NotFoundError(f"thread not found: {thread_id}")
        if str(thread["status"]) != "SUSPENDED":
            raise ConflictError(
                f"thread {thread_id} is {thread['status']}, expected SUSPENDED"
            )
        used_tokens = int(thread["used_tokens"])
        budget_tokens_now = int(thread["budget_tokens"])
        if budget_tokens_now > 0:
            # The brake can stop before the cap when the next call would not fit,
            # so headroom is measured against that call, not just what was spent.
            projected = self._projected_next_call(thread_id)
            if used_tokens + max(projected, 1) > budget_tokens_now:
                raise ConflictError(
                    f"token budget still exhausted: used_tokens={used_tokens}"
                    f" + next call={projected} > budget_tokens={budget_tokens_now};"
                    " raise --budget-tokens"
                )
        used_usd = float(thread["used_usd"])
        budget_usd_now = float(thread["budget_usd"])
        if budget_usd_now > 0:
            projected_usd = self._projected_next_call_usd(thread_id)
            if used_usd + max(projected_usd, 1e-9) > budget_usd_now:
                raise ConflictError(
                    f"cost budget still exhausted: used_usd={used_usd:.4f}"
                    f" + next call={projected_usd:.4f} > budget_usd={budget_usd_now:.4f};"
                    " raise --budget-usd"
                )
        last_step_no = int(thread["last_step_no"])
        max_steps_now = int(thread["max_steps"])
        if max_steps_now > 0 and last_step_no >= max_steps_now:
            raise ConflictError(
                f"step budget still exhausted: last_step_no={last_step_no}"
                f" >= max_steps={max_steps_now}; raise --max-steps"
            )
        return self.transition(thread_id, "resume", actor=actor)

    def _projected_next_call(self, thread_id: str) -> int:
        """What the brake measured for the call it refused; 0 when it never ran."""
        event = repo_events.latest_event(
            self.db.conn, thread_id, EventType.BUDGET_EXHAUSTED.value
        )
        if event is None:
            return 0
        value = event.payload.get("projected_tokens")
        return int(value) if isinstance(value, int) else 0

    def _projected_next_call_usd(self, thread_id: str) -> float:
        """What the cost brake measured for the call it refused; 0 when absent."""
        event = repo_events.latest_event(
            self.db.conn, thread_id, EventType.BUDGET_EXHAUSTED.value
        )
        if event is None:
            return 0.0
        value = event.payload.get("projected_usd")
        return float(value) if isinstance(value, (int, float)) else 0.0

    def append_event(
        self,
        thread_id: str,
        event_type: str,
        *,
        actor: str = "system",
        payload: dict[str, Any] | None = None,
        step_id: str | None = None,
        owner: str | None = None,
    ) -> Event:
        with self.db.transaction() as conn:
            self._require_lease_owner(
                conn, thread_id, owner, allow_released=True
            )
            return repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=event_type,
                actor=actor,
                payload=payload,
                step_id=step_id,
            )

    # ------------------------------------------------------------------ messages
    def append_message(
        self,
        thread_id: str,
        *,
        role: str,
        content: str | None = None,
        tool_calls: list[dict[str, Any]] | None = None,
        tool_call_id: str | None = None,
        owner: str | None = None,
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            self._require_lease_owner(conn, thread_id, owner)
            return repo_messages.append_message(
                conn,
                thread_id=thread_id,
                role=role,
                content=content,
                tool_calls=tool_calls,
                tool_call_id=tool_call_id,
            )

    # ----------------------------------------------------------- approvals/policy
    def _project_policy(self, conn: sqlite3.Connection, thread_id: str) -> dict[str, Any]:
        thread = repo_threads.get_thread(conn, thread_id)
        if thread is None:
            raise NotFoundError(f"thread not found: {thread_id}")
        project = repo_projects.get_project(conn, str(thread["project_id"]))
        if project is None or not project["policy_json"]:
            return {}
        try:
            value = json.loads(project["policy_json"])
        except json.JSONDecodeError:
            return {}
        return value if isinstance(value, dict) else {}

    def evaluate_tool(self, thread_id: str, tool: str, args: dict[str, Any]) -> ToolDecision:
        with self.db.transaction() as conn:
            policy = self._project_policy(conn, thread_id)
        return evaluate(tool, args, policy)

    def get_project_policy(self, thread_id: str) -> dict[str, Any]:
        with self.db.transaction() as conn:
            return self._project_policy(conn, thread_id)

    def update_project_policy(self, project_name: str, updates: dict[str, Any]) -> dict[str, Any]:
        with self.db.transaction() as conn:
            project = repo_projects.get_project_by_name(conn, project_name)
            if project is None:
                raise NotFoundError(f"project not found: {project_name}")
            try:
                policy = json.loads(project["policy_json"] or "{}")
            except json.JSONDecodeError:
                policy = {}
            if not isinstance(policy, dict):
                policy = {}
            policy.update(updates)
            repo_projects.update_policy(conn, project_name, json.dumps(policy, ensure_ascii=False))
            return policy

    def find_project_by_github_repo(self, repo: str) -> sqlite3.Row | None:
        for project in self.list_projects():
            try:
                policy = json.loads(project["policy_json"] or "{}")
            except json.JSONDecodeError:
                continue
            if isinstance(policy, dict) and policy.get("github_repo") == repo:
                return project
        return None

    def claim_webhook_delivery(
        self,
        delivery_id: str,
        *,
        event: str,
        repo: str | None = None,
        pr_number: int | None = None,
    ) -> bool:
        with self.db.transaction() as conn:
            return repo_webhooks.claim(
                conn,
                delivery_id=delivery_id,
                event=event,
                repo=repo,
                pr_number=pr_number,
            )

    def mark_webhook_thread(self, delivery_id: str, thread_id: str) -> None:
        with self.db.transaction() as conn:
            repo_webhooks.mark_thread(conn, delivery_id, thread_id)

    def release_webhook_delivery(self, delivery_id: str) -> None:
        with self.db.transaction() as conn:
            repo_webhooks.release(conn, delivery_id)

    def prune_webhook_deliveries(self, days: int = 30) -> int:
        cutoff = to_iso(utcnow() - timedelta(days=max(days, 0)))
        with self.db.transaction() as conn:
            return repo_webhooks.prune(conn, cutoff)

    def export_thread_snapshot(self, thread_id: str) -> dict[str, Any]:
        thread = self.get_thread(thread_id)
        if thread is None:
            raise NotFoundError(f"thread not found: {thread_id}")
        events = [
            {
                "id": event.id,
                "seq": event.seq,
                "type": event.type,
                "actor": event.actor,
                "step_id": event.step_id,
                "payload": event.payload,
                "schema_v": event.schema_v,
                "created_at": event.created_at,
            }
            for event in self.list_events(thread_id, after_seq=0, limit=100000)
        ]
        steps = []
        for step in repo_steps.list_steps(self.db.conn, thread_id):
            item = dict(step)
            raw = item.pop("output_json", None)
            if raw:
                try:
                    item["output"] = json.loads(raw)
                except json.JSONDecodeError:
                    item["output"] = raw
            steps.append(item)
        tool_calls = []
        for row in repo_tool_calls.list_for_thread(self.db.conn, thread_id):
            item = dict(row)
            for key in ("args_json", "result_json"):
                raw = item.pop(key, None)
                if raw:
                    try:
                        item[key.removesuffix("_json")] = json.loads(raw)
                    except json.JSONDecodeError:
                        item[key.removesuffix("_json")] = raw
            tool_calls.append(item)
        artifacts = [dict(row) for row in repo_artifacts.list_artifacts(self.db.conn, thread_id)]
        approvals = []
        for row in repo_approvals.list_approvals(self.db.conn, thread_id=thread_id):
            item = dict(row)
            raw = item.pop("request_json", None)
            if raw:
                try:
                    item["request"] = json.loads(raw)
                except json.JSONDecodeError:
                    item["request"] = raw
            approvals.append(item)
        thread_data = dict(thread)
        raw_input = thread_data.pop("input_json", None)
        if raw_input:
            try:
                thread_data["input"] = json.loads(raw_input)
            except json.JSONDecodeError:
                thread_data["input"] = raw_input
        return {
            "schema_version": 1,
            "exported_at": utcnow_iso(),
            "thread": thread_data,
            "events": events,
            "steps": steps,
            "tool_calls": tool_calls,
            "artifacts": artifacts,
            "approvals": approvals,
            "messages": self.list_messages(thread_id),
        }

    def get_tool_call(
        self, tool_call_id: str | None, *, thread_id: str | None = None
    ) -> sqlite3.Row | None:
        if not tool_call_id:
            return None
        return repo_tool_calls.get_by_call_id(
            self.db.conn, tool_call_id, thread_id=thread_id
        )

    def has_tool_result_message(self, thread_id: str, tool_call_id: str) -> bool:
        return repo_messages.has_tool_result(self.db.conn, thread_id, tool_call_id)

    def list_tool_calls(self, thread_id: str) -> list[sqlite3.Row]:
        return repo_tool_calls.list_for_thread(self.db.conn, thread_id)

    def begin_tool_call(
        self,
        thread_id: str,
        tool_call_id: str | None,
        tool: str,
        args: dict[str, Any],
        risk: str,
        *,
        step_id: str | None = None,
        owner: str | None = None,
    ) -> sqlite3.Row:
        """Persist execution intent before a tool can produce an external side effect."""
        canonical = json.dumps(
            args, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
        )
        dedupe_key = hashlib.sha256(
            f"{thread_id}\0{tool}\0{canonical}".encode()
        ).hexdigest()
        with self.db.transaction() as conn:
            self._require_lease_owner(conn, thread_id, owner)
            thread = repo_threads.get_thread(conn, thread_id)
            if thread is None:
                raise NotFoundError(f"thread not found: {thread_id}")
            if thread["status"] != "RUNNING":
                raise ConflictError(f"thread {thread_id} is {thread['status']}, expected RUNNING")
            existing = (
                repo_tool_calls.get_by_call_id(
                    conn, tool_call_id, thread_id=thread_id
                )
                if tool_call_id
                else None
            )
            reused = existing is not None
            if existing is not None:
                status = str(existing["status"])
                if status in {"unknown", "denied"}:
                    raise ConflictError(f"tool call {tool_call_id} is {status}")
                row_id = str(existing["id"])
                if status not in {"running", "succeeded"} and not repo_tool_calls.mark_running(
                    conn, row_id, step_id=step_id, risk=risk
                ):
                    raise ConflictError(f"tool call {tool_call_id} changed while starting")
            else:
                row_id = repo_tool_calls.create_tool_call(
                    conn,
                    thread_id=thread_id,
                    step_id=step_id,
                    tool_name=tool,
                    args=args,
                    status="running",
                    risk=risk,
                    tool_call_id=tool_call_id,
                    dedupe_key=dedupe_key,
                    started_at=utcnow_iso(),
                )
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.TOOL_CALL_PROPOSED,
                actor="supervisor",
                step_id=step_id,
                payload={
                    "tool_call_id": tool_call_id,
                    "tool": tool,
                    "risk": risk,
                    "dedupe_key": dedupe_key,
                    "reused": reused,
                },
            )
            row = repo_tool_calls.get_tool_call(conn, row_id)
            assert row is not None
            return row

    def park_tool_call(
        self,
        thread_id: str,
        step_id: str | None,
        tool: str,
        args: dict[str, Any],
        tool_call_id: str | None,
        decision: ToolDecision,
        owner: str | None = None,
    ) -> str:
        """Persist an awaiting-approval tool call and park the thread. Returns approval id."""
        with self.db.transaction() as conn:
            self._require_lease_owner(conn, thread_id, owner)
            thread = repo_threads.get_thread(conn, thread_id)
            if thread is None:
                raise NotFoundError(f"thread not found: {thread_id}")
            if thread["status"] != "RUNNING":
                raise ConflictError(f"thread {thread_id} is {thread['status']}, expected RUNNING")
            step = repo_steps.get_step(conn, step_id) if step_id else None
            call_row_id = repo_tool_calls.create_tool_call(
                conn,
                thread_id=thread_id,
                step_id=step_id,
                tool_name=tool,
                args=args,
                status="awaiting_approval",
                risk=decision.risk,
                tool_call_id=tool_call_id,
            )
            approval_id = repo_approvals.create_approval(
                conn,
                thread_id=thread_id,
                tool_call_id=call_row_id,
                request={
                    "tool": tool,
                    "args": args,
                    "risk": decision.risk,
                    "reason": decision.reason,
                },
            )
            repo_tool_calls.set_status(
                conn, call_row_id, "awaiting_approval", approval_id=approval_id
            )
            if step is not None:
                repo_steps.finish_step(
                    conn,
                    thread_id=thread_id,
                    step_no=int(step["step_no"]),
                    attempt=int(step["attempt"]),
                    status="interrupted",
                )
                repo_events.append_event(
                    conn,
                    thread_id=thread_id,
                    type=EventType.STEP_INTERRUPTED,
                    actor="supervisor",
                    step_id=step_id,
                    payload={"step_no": int(step["step_no"]), "reason": "awaiting_approval"},
                )
            updated = repo_threads.update_status_cas(
                conn, thread_id, "RUNNING", "WAITING_APPROVAL"
            )
            if not updated:
                raise ConflictError(f"thread {thread_id} changed while parking")
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.THREAD_STATUS_CHANGED,
                actor="supervisor",
                payload={
                    "from": "RUNNING",
                    "to": "WAITING_APPROVAL",
                    "trigger": "approval_required",
                    "tool": tool,
                },
            )
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.APPROVAL_REQUESTED,
                actor="supervisor",
                payload={
                    "approval_id": approval_id,
                    "tool": tool,
                    "args": args,
                    "risk": decision.risk,
                },
            )
            repo_leases.release(
                conn, repo_leases.thread_resource(thread_id), owner=owner
            )
            return approval_id

    def record_tool_result(
        self,
        thread_id: str,
        tool_call_id: str | None,
        tool: str,
        args: dict[str, Any],
        risk: str,
        result: dict[str, Any],
        *,
        call_row_id: str | None = None,
        owner: str | None = None,
    ) -> None:
        with self.db.transaction() as conn:
            self._require_lease_owner(conn, thread_id, owner)
            if call_row_id:
                existing = repo_tool_calls.get_tool_call(conn, call_row_id)
                if existing is not None and existing["thread_id"] != thread_id:
                    raise ConflictError("tool intent belongs to another thread")
            else:
                existing = (
                    repo_tool_calls.get_by_call_id(
                        conn, tool_call_id, thread_id=thread_id
                    )
                    if tool_call_id
                    else None
                )
            if existing is None:
                raise ConflictError("tool result has no persisted execution intent")
            if existing["status"] == "unknown":
                raise ConflictError("cannot overwrite an unknown tool result")
            repo_tool_calls.set_status(
                conn, str(existing["id"]), "succeeded", result=result
            )

    def record_tool_denied(
        self,
        thread_id: str,
        tool_call_id: str | None,
        tool: str,
        args: dict[str, Any],
        risk: str,
        reason: str,
        owner: str | None = None,
    ) -> None:
        with self.db.transaction() as conn:
            self._require_lease_owner(conn, thread_id, owner)
            existing = (
                repo_tool_calls.get_by_call_id(
                    conn, tool_call_id, thread_id=thread_id
                )
                if tool_call_id
                else None
            )
            if existing is None:
                row_id = repo_tool_calls.create_tool_call(
                    conn,
                    thread_id=thread_id,
                    step_id=None,
                    tool_name=tool,
                    args=args,
                    status="denied",
                    risk=risk,
                    tool_call_id=tool_call_id,
                )
            else:
                row_id = str(existing["id"])
            repo_tool_calls.set_status(conn, row_id, "denied", error=reason)

    def get_approval(self, approval_id: str) -> sqlite3.Row | None:
        return repo_approvals.get_approval(self.db.conn, approval_id)

    def list_approvals(
        self, *, status: str | None = None, thread_id: str | None = None
    ) -> list[sqlite3.Row]:
        return repo_approvals.list_approvals(
            self.db.conn,
            status=status,
            thread_id=thread_id,
            require_parked_thread=status == "pending",
        )

    def decide_approval(
        self,
        approval_id: str,
        *,
        decision: str,
        reviewer: str = "user",
        reason: str | None = None,
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            approval = repo_approvals.get_approval(conn, approval_id)
            if approval is None:
                raise NotFoundError(f"approval not found: {approval_id}")
            if approval["status"] != "pending":
                raise ConflictError(f"approval is already {approval['status']}")
            thread_id = str(approval["thread_id"])
            thread = repo_threads.get_thread(conn, thread_id)
            if thread is None:
                raise NotFoundError(f"thread not found: {thread_id}")
            if thread["status"] != "WAITING_APPROVAL":
                raise ConflictError(
                    f"thread {thread_id} is {thread['status']}, expected WAITING_APPROVAL"
                )
            call_row_id = str(approval["tool_call_id"] or "")
            call = repo_tool_calls.get_tool_call(conn, call_row_id)
            repo_approvals.decide(
                conn,
                approval_id,
                decision=decision,
                reviewer=reviewer,
                reason=reason,
            )
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.APPROVAL_DECIDED,
                actor=reviewer,
                payload={"approval_id": approval_id, "decision": decision, "reason": reason},
            )
            if decision == "approve":
                if call is not None:
                    repo_tool_calls.set_status(conn, call_row_id, "approved")
            else:
                if call is not None:
                    repo_tool_calls.set_status(
                        conn, call_row_id, "denied", error=reason or "rejected by user"
                    )
                    repo_messages.append_message(
                        conn,
                        thread_id=thread_id,
                        role="tool",
                        content=f"DENIED by user: {reason or 'rejected'}",
                        tool_call_id=call["tool_call_id"],
                    )
            updated = repo_threads.update_status_cas(
                conn, thread_id, "WAITING_APPROVAL", "PENDING"
            )
            if not updated:
                raise ConflictError(f"thread {thread_id} changed while approving")
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.THREAD_STATUS_CHANGED,
                actor="user",
                payload={
                    "from": "WAITING_APPROVAL",
                    "to": "PENDING",
                    "trigger": "requeue",
                },
            )
            repo_leases.release(conn, repo_leases.thread_resource(thread_id))
            request = {}
            try:
                request = json.loads(approval["request_json"])
            except json.JSONDecodeError:
                request = {}
            return {
                "approval_id": approval_id,
                "thread_id": thread_id,
                "decision": decision,
                "thread_status": "PENDING",
                "tool": request.get("tool"),
                "args": request.get("args"),
            }

    def list_messages(self, thread_id: str) -> list[dict[str, Any]]:
        return repo_messages.list_messages(self.db.conn, thread_id)

    def record_usage(
        self,
        thread_id: str,
        step_id: str | None,
        *,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        total_tokens: int,
        latency_ms: int = 0,
        purpose: str = "agent",
        owner: str | None = None,
    ) -> None:
        with self.db.transaction() as conn:
            self._require_lease_owner(conn, thread_id, owner)
            thread = repo_threads.get_thread(conn, thread_id)
            if thread is None:
                raise NotFoundError(f"thread not found: {thread_id}")
            usd = (
                usage_usd(
                    model,
                    self.home,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                )
                if self.home is not None
                else None
            )
            repo_usage.record_usage(
                conn,
                thread_id=thread_id,
                project_id=str(thread["project_id"]),
                step_id=step_id,
                purpose=purpose,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                usd=usd or 0.0,
                estimated=1 if usd is not None else 0,
                latency_ms=latency_ms,
            )
            repo_events.append_event(
                conn,
                thread_id=thread_id,
                type=EventType.LLM_USAGE,
                actor="supervisor",
                step_id=step_id,
                payload={
                    "model": model,
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": total_tokens,
                    "latency_ms": latency_ms,
                    "usd": usd,
                },
            )

    def usage_summary(self, thread_id: str) -> dict[str, Any]:
        row = repo_usage.thread_summary(self.db.conn, thread_id)
        return {
            "tokens": int(row["tokens"]),
            "completion_tokens": int(row["completion_tokens"]),
            "usd": float(row["usd"]),
            "priced": bool(int(row["priced"])),
            "calls": int(row["calls"]),
        }

    # ---------------------------------------------------------------- helpers
    def recover_leases(self) -> list[sqlite3.Row]:
        return repo_leases.list_leases(self.db.conn)


def service_for(settings: Settings) -> ThreadService:
    from lofri.store import apply_migrations

    settings.ensure_dirs()
    db = Database(settings.db_path)
    apply_migrations(db)
    return ThreadService(db, max_attempts=settings.max_attempts, home=settings.home)
