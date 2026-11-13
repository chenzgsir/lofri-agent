"""Background run manager: the web API and CLI share the same durable supervisor."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from lofri.config import Settings
from lofri.errors import CapabilityError, ConflictError, LofriError, NotFoundError
from lofri.events.models import EventType
from lofri.llm.client import LLMClient, build_llm
from lofri.runner.supervisor import WorkerSupervisor
from lofri.server.schemas import RunRequest
from lofri.service.capabilities import preflight_task
from lofri.service.project_env import ensure as ensure_project_env
from lofri.service.provisioning import provision
from lofri.service.thread_service import ThreadService
from lofri.service.workspace_audit import audit_workspace
from lofri.timeutil import utcnow_iso

LlmFactory = Callable[[Settings], LLMClient]


@dataclass
class RunRecord:
    thread_id: str
    state: str = "running"
    started_at: str = ""
    finished_at: str | None = None
    error: str | None = None
    provider: str | None = None
    model: str | None = None
    mode: str = "agent"
    max_steps: int = 24
    provider_override: str | None = None
    model_override: str | None = None


class RunManager:
    def __init__(
        self,
        service: ThreadService,
        settings: Settings,
        *,
        llm_factory: LlmFactory = build_llm,
    ) -> None:
        self.service = service
        self.settings = settings
        self.llm_factory = llm_factory
        self._lock = threading.Lock()
        self._runs: dict[str, RunRecord] = {}
        self._supervisors: dict[str, WorkerSupervisor] = {}

    def get(self, thread_id: str) -> RunRecord | None:
        return self._runs.get(thread_id)

    def active_count(self) -> int:
        with self._lock:
            return sum(1 for record in self._runs.values() if record.state == "running")

    def active_thread_ids(self) -> list[str]:
        with self._lock:
            return [
                thread_id
                for thread_id, record in self._runs.items()
                if record.state == "running"
            ]

    def steer(self, thread_id: str, content: str) -> bool:
        """Inject a message into a running Executor; False when it is not live."""
        if not content:
            return False
        with self._lock:
            supervisor = self._supervisors.get(thread_id)
        if supervisor is None:
            return False
        try:
            supervisor.steer(content)
        except LofriError:
            return False
        return True

    def start(self, thread_id: str, request: RunRequest) -> RunRecord:
        thread = self.service.get_thread(thread_id)
        if thread is None:
            raise NotFoundError(f"thread not found: {thread_id}")
        if str(thread["status"]) == "SUSPENDED":
            self.service.transition(thread_id, "resume", actor="web")
            thread = self.service.get_thread(thread_id)
        if thread is None:
            raise NotFoundError(f"thread not found after {thread_id}")
        try:
            input_value = json.loads(str(thread["input_json"] or "{}"))
        except (TypeError, ValueError):
            input_value = {}
        goal = str(input_value.get("goal") or "") if isinstance(input_value, dict) else ""
        plan = preflight_task(goal)
        self.service.append_event(
            thread_id,
            EventType.PREFLIGHT,
            actor="supervisor",
            payload={"preflight": plan.as_dict()},
        )
        if plan.install:
            policy = self.service.get_project_policy(thread_id)
            allowed_provisioning = policy.get("allowed_provisioning")
            if isinstance(allowed_provisioning, list):
                denied = [
                    str(item.get("package"))
                    for item in plan.install
                    if str(item.get("package")) not in allowed_provisioning
                ]
                if denied:
                    raise CapabilityError(
                        "provisioning blocked by project policy: "
                        + ", ".join(denied)
                    )
            if not self.settings.auto_provision:
                raise CapabilityError(
                    f"capability preflight blocked: {plan.reason}; "
                    f"fallback={plan.fallback or 'none'}"
                )
            try:
                env = ensure_project_env(
                    str(thread["project_name"]), self.settings.home
                )
            except Exception as exc:
                raise CapabilityError(f"project env failed: {exc}") from exc
            self.service.set_thread_env(thread_id, str(env.path))
            install = provision(plan.as_dict(), python=str(env.python))
            self.service.append_event(
                thread_id,
                EventType.PROVISION,
                actor="supervisor",
                payload={
                    "provision": install.as_dict(),
                    "environment": env.as_dict(),
                },
            )
            if not install.ok:
                raise CapabilityError(
                    f"provisioning failed: {install.error}; "
                    f"fallback={plan.fallback or 'none'}"
                )
        if plan.action == "block":
            raise CapabilityError(
                f"capability preflight blocked: {plan.reason}; "
                f"fallback={plan.fallback or 'none'}"
            )
        effective_steps = max(request.max_steps, plan.recommended_max_steps)
        with self._lock:
            existing = self._runs.get(thread_id)
            if existing is not None and existing.state == "running":
                raise ConflictError("thread is already running in the web server")
            settings = self.settings
            updates: dict[str, object] = {}
            if request.provider:
                updates["llm_provider"] = request.provider
            if request.model:
                updates["llm_model"] = request.model
            if updates:
                settings = settings.model_copy(update=updates)
            llm = None
            if request.mode == "agent":
                llm = self.llm_factory(settings)
            record = RunRecord(
                thread_id=thread_id,
                started_at=utcnow_iso(),
                provider=settings.llm_provider,
                model=settings.llm_model,
                mode=request.mode,
                max_steps=effective_steps,
                provider_override=request.provider,
                model_override=request.model,
            )
            self._runs[thread_id] = record

        thread_obj = threading.Thread(
            target=self._execute,
            args=(record, request, llm),
            daemon=True,
            name=f"lofri-run-{thread_id}",
        )
        thread_obj.start()
        return record

    def _execute(self, record: RunRecord, request: RunRequest, llm: LLMClient | None) -> None:
        try:
            supervisor = WorkerSupervisor(
                self.service,
                record.thread_id,
                mode=request.mode,
                max_steps=record.max_steps,
                crash_after=request.crash_after,
                heartbeat_s=self.settings.worker_heartbeat_s,
                timeout_s=max(self.settings.worker_timeout_s, 180.0),
                lease_ttl_s=self.settings.lease_ttl_s,
                llm=llm,
                settings=self.settings,
            )
            with self._lock:
                self._supervisors[record.thread_id] = supervisor
            status = supervisor.run()
            if status == "WAITING_APPROVAL":
                record.state = "waiting_approval"
            elif status == "SUSPENDED":
                record.state = "suspended"
            else:
                record.state = "completed"
        except LofriError as exc:
            record.state = "error"
            record.error = f"{type(exc).__name__}: {exc}"
        except Exception as exc:  # keep the run visible in the UI
            record.state = "error"
            record.error = f"{type(exc).__name__}: {exc}"
        finally:
            record.finished_at = utcnow_iso()
            with self._lock:
                self._supervisors.pop(record.thread_id, None)
            self._audit_workspace(record)
            self._report_superagent(record)

    def _audit_workspace(self, record: RunRecord) -> None:
        """Record changed files against the goal for every Web Thread."""
        try:
            from lofri.events.models import EventType

            thread = self.service.get_thread(record.thread_id)
            if thread is None:
                return
            try:
                input_value = json.loads(str(thread["input_json"] or "{}"))
            except (TypeError, ValueError):
                input_value = {}
            goal = str(input_value.get("goal") or "") if isinstance(input_value, dict) else ""
            audit = audit_workspace(
                goal,
                Path(str(thread["workspace_dir"])),
                [
                    str(row["rel_path"] or row["name"])
                    for row in self.service.list_artifacts(record.thread_id)
                ],
            )
            if audit.get("available"):
                self.service.append_event(
                    record.thread_id,
                    EventType.WORKSPACE_AUDIT,
                    actor="supervisor",
                    payload={"workspace_audit": audit},
                )
        except Exception:
            # Auditing must never mask the Executor result.
            return

    def _report_superagent(self, record: RunRecord) -> None:
        """Bridge terminal Executor Sessions back to their Superagent Assignment."""
        try:
            from lofri.superagent.service import SuperagentService

            thread = self.service.get_thread(record.thread_id)
            if thread is None:
                return
            status = str(thread["status"])
            if status not in {"COMPLETED", "FAILED", "CANCELLED", "SUSPENDED"}:
                return
            summary = record.error or str(thread["summary"] or "") or status
            SuperagentService(self.service.db, self.service).report_executor(
                record.thread_id, status, summary
            )
        except Exception:
            # Reporting must never mask the Executor result.
            return

    def wait(self, thread_id: str, timeout_s: float = 10.0) -> RunRecord | None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            record = self._runs.get(thread_id)
            if record is not None and record.state != "running":
                return record
            time.sleep(0.05)
        return self._runs.get(thread_id)

    def resume(self, thread_id: str) -> RunRecord:
        """Resume after approval, keeping the original run's budget/target."""
        previous = self._runs.get(thread_id)
        if previous is None:
            return self.start(thread_id, RunRequest())
        # The approval can be decided the instant the worker parks, before the
        # old run thread has marked itself waiting_approval. Let it settle.
        deadline = time.monotonic() + 5.0
        while previous.state == "running" and time.monotonic() < deadline:
            time.sleep(0.05)
        if previous.state == "running":
            raise ConflictError("previous run is still stopping; retry approval resume")
        return self.start(
            thread_id,
            RunRequest(
                provider=previous.provider_override,
                model=previous.model_override,
                mode=previous.mode,
                max_steps=previous.max_steps,
            ),
        )
