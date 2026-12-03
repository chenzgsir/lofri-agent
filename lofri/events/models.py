"""Event types and envelope shared by service, CLI and (later) SSE/UI."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import StrEnum
from sqlite3 import Row
from typing import Any


class EventType(StrEnum):
    THREAD_CREATED = "thread.created"
    THREAD_STATUS_CHANGED = "thread.status_changed"
    THREAD_COMPLETED = "thread.completed"
    THREAD_FAILED = "thread.failed"
    THREAD_SUSPENDED = "thread.suspended"
    THREAD_CANCELLED = "thread.cancelled"
    WORKSPACE_AUDIT = "workspace.audit"
    PREFLIGHT = "preflight"
    PROVISION = "provision"
    SCHEDULER_QUEUED = "scheduler.queued"
    SCHEDULER_CLAIMED = "scheduler.claimed"
    SCHEDULER_RECOVERED = "scheduler.recovered"
    WORKER_STARTED = "worker.started"
    WORKER_EXITED = "worker.exited"
    WORKER_HEARTBEAT_LOST = "worker.heartbeat_lost"
    STEP_STARTED = "step.started"
    STEP_FINISHED = "step.finished"
    STEP_INTERRUPTED = "step.interrupted"
    LLM_REQUEST = "llm.request"
    LLM_USAGE = "llm.usage"
    LLM_FALLBACK = "llm.fallback"
    LLM_ERROR = "llm.error"
    ASSISTANT_DELTA = "assistant.delta"
    MESSAGE_APPENDED = "message.appended"
    TOOL_CALL_PROPOSED = "tool_call.proposed"
    TOOL_CALL_AWAITING_APPROVAL = "tool_call.awaiting_approval"
    TOOL_CALL_GRANTED = "tool_call.granted"
    TOOL_CALL_DENIED = "tool_call.denied"
    TOOL_CALL_RESULT = "tool_call.result"
    TOOL_CALL_UNKNOWN = "tool_call.unknown"
    TOOL_JOB_STARTED = "tool_job.started"
    TOOL_JOB_COMPLETED = "tool_job.completed"
    TOOL_JOB_UNKNOWN = "tool_job.unknown"
    APPROVAL_REQUESTED = "approval.requested"
    APPROVAL_DECIDED = "approval.decided"
    APPROVAL_EXPIRED = "approval.expired"
    CONTEXT_COMPACTED = "context.compacted"
    BUDGET_WARNING = "budget.warning"
    BUDGET_EXHAUSTED = "budget.exhausted"
    BUDGET_UPDATED = "budget.updated"
    ITERATION_ENABLED = "iteration.enabled"
    ITERATION_CONTINUED = "iteration.continued"
    ITERATION_FAILED = "iteration.failed"
    ITERATION_STOPPED = "iteration.stopped"
    ARTIFACT_CREATED = "artifact.created"
    USER_MESSAGE = "user.message"
    USER_CANCEL = "user.cancel"
    TRIGGER_RECEIVED = "trigger.received"
    TRIGGER_IGNORED = "trigger.ignored"
    TRIGGER_ADMITTED = "trigger.admitted"
    EVAL_DECIDED = "eval.decided"
    SOURCE_ERROR = "source.error"
    SYSTEM_ERROR = "system.error"
    LOG_LINE = "log.line"


@dataclass(slots=True)
class Event:
    id: str
    thread_id: str
    seq: int
    type: str
    actor: str
    step_id: str | None
    payload: dict[str, Any] = field(default_factory=dict)
    schema_v: int = 1
    created_at: str = ""

    @classmethod
    def from_row(cls, row: Row) -> Event:
        try:
            payload = json.loads(row["payload_json"])
        except json.JSONDecodeError:
            payload = {"_raw": row["payload_json"]}
        return cls(
            id=row["id"],
            thread_id=row["thread_id"],
            seq=row["seq"],
            type=row["type"],
            actor=row["actor"],
            step_id=row["step_id"],
            payload=payload,
            schema_v=row["schema_v"],
            created_at=row["created_at"],
        )


def dump_payload(payload: dict[str, Any] | None) -> str:
    return json.dumps(payload or {}, ensure_ascii=False, sort_keys=True)
