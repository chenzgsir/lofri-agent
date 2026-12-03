"""Thread state machine: the only legal way to change thread status."""

from __future__ import annotations

from enum import StrEnum

from lofri.errors import IllegalTransition


class ThreadStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    WAITING_INPUT = "WAITING_INPUT"
    SUSPENDED = "SUSPENDED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


TERMINAL: frozenset[ThreadStatus] = frozenset(
    {ThreadStatus.COMPLETED, ThreadStatus.FAILED, ThreadStatus.CANCELLED}
)

_TRANSITIONS: dict[tuple[ThreadStatus, str], ThreadStatus] = {
    (ThreadStatus.PENDING, "claim"): ThreadStatus.RUNNING,
    (ThreadStatus.PENDING, "cancel"): ThreadStatus.CANCELLED,
    (ThreadStatus.RUNNING, "approval_required"): ThreadStatus.WAITING_APPROVAL,
    (ThreadStatus.RUNNING, "input_required"): ThreadStatus.WAITING_INPUT,
    (ThreadStatus.RUNNING, "suspend"): ThreadStatus.SUSPENDED,
    (ThreadStatus.RUNNING, "complete"): ThreadStatus.COMPLETED,
    (ThreadStatus.RUNNING, "fail"): ThreadStatus.FAILED,
    (ThreadStatus.RUNNING, "recover"): ThreadStatus.PENDING,
    (ThreadStatus.RUNNING, "cancel"): ThreadStatus.CANCELLED,
    (ThreadStatus.WAITING_APPROVAL, "approve"): ThreadStatus.RUNNING,
    (ThreadStatus.WAITING_APPROVAL, "reject"): ThreadStatus.RUNNING,
    (ThreadStatus.WAITING_APPROVAL, "requeue"): ThreadStatus.PENDING,
    (ThreadStatus.WAITING_APPROVAL, "iterate"): ThreadStatus.PENDING,
    (ThreadStatus.WAITING_APPROVAL, "cancel"): ThreadStatus.CANCELLED,
    (ThreadStatus.WAITING_INPUT, "user_message"): ThreadStatus.RUNNING,
    (ThreadStatus.WAITING_INPUT, "cancel"): ThreadStatus.CANCELLED,
    (ThreadStatus.SUSPENDED, "resume"): ThreadStatus.PENDING,
    (ThreadStatus.SUSPENDED, "cancel"): ThreadStatus.CANCELLED,
    (ThreadStatus.COMPLETED, "iterate"): ThreadStatus.PENDING,
}


def can_transition(current: ThreadStatus | str, trigger: str) -> bool:
    return (ThreadStatus(current), trigger) in _TRANSITIONS


def next_status(current: ThreadStatus | str, trigger: str) -> ThreadStatus:
    current_status = ThreadStatus(current)
    try:
        return _TRANSITIONS[(current_status, trigger)]
    except KeyError as exc:
        raise IllegalTransition(current_status.value, trigger) from exc


def is_terminal(current: ThreadStatus | str) -> bool:
    return ThreadStatus(current) in TERMINAL
