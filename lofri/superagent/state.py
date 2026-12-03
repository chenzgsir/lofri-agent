"""Superagent state machines: Ticket, Assignment and Report semantics.

Only the service layer may call these transitions; repositories only persist the
result. The stage vocabulary mirrors DSH 003: it answers "who is this waiting
for", not an internal status code.
"""

from __future__ import annotations

from enum import StrEnum

from lofri.errors import IllegalTransition


class TicketState(StrEnum):
    OPEN = "open"
    ENDED = "ended"


class AssignmentState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    ENDED = "ended"


class ReportKind(StrEnum):
    PROGRESS = "progress"
    WAITING = "waiting"
    READY = "ready"
    BLOCKED = "blocked"
    FAILED = "failed"
    DROPPED = "dropped"


class GoalState(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"
    COMPLETED = "completed"


class GoalItemState(StrEnum):
    PLANNED = "planned"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    BLOCKED = "blocked"
    SKIPPED = "skipped"


class TicketStage(StrEnum):
    WORKING_QUEUED = "working/queued"
    WORKING = "working"
    IDLE = "idle"
    PERSON_REVIEW = "person/review"
    PERSON_BLOCKED = "person/blocked"
    PERSON_FAILED = "person/failed"
    PERSON_ANSWER = "person/answer"
    PERSON_DELIVERY = "person/delivery"
    ENDED = "ended"


_TICKET_TRANSITIONS: dict[tuple[TicketState, str], TicketState] = {
    (TicketState.OPEN, "complete"): TicketState.ENDED,
    (TicketState.OPEN, "drop"): TicketState.ENDED,
    (TicketState.OPEN, "stop"): TicketState.ENDED,
    (TicketState.ENDED, "resume"): TicketState.OPEN,
}

_ASSIGNMENT_TRANSITIONS: dict[tuple[AssignmentState, str], AssignmentState] = {
    (AssignmentState.PENDING, "launch"): AssignmentState.RUNNING,
    (AssignmentState.PENDING, "cancel"): AssignmentState.ENDED,
    (AssignmentState.RUNNING, "end"): AssignmentState.ENDED,
    (AssignmentState.RUNNING, "fail"): AssignmentState.ENDED,
    (AssignmentState.ENDED, "resume"): AssignmentState.RUNNING,
}

_GOAL_TRANSITIONS: dict[tuple[GoalState, str], GoalState] = {
    (GoalState.ACTIVE, "pause"): GoalState.PAUSED,
    (GoalState.ACTIVE, "complete"): GoalState.COMPLETED,
    (GoalState.PAUSED, "resume"): GoalState.ACTIVE,
    (GoalState.PAUSED, "complete"): GoalState.COMPLETED,
}

_GOAL_ITEM_TRANSITIONS: dict[tuple[GoalItemState, str], GoalItemState] = {
    (GoalItemState.PLANNED, "queue"): GoalItemState.QUEUED,
    (GoalItemState.PLANNED, "block"): GoalItemState.BLOCKED,
    (GoalItemState.PLANNED, "skip"): GoalItemState.SKIPPED,
    (GoalItemState.QUEUED, "launch"): GoalItemState.RUNNING,
    (GoalItemState.QUEUED, "block"): GoalItemState.BLOCKED,
    (GoalItemState.QUEUED, "skip"): GoalItemState.SKIPPED,
    (GoalItemState.RUNNING, "done"): GoalItemState.DONE,
    (GoalItemState.RUNNING, "block"): GoalItemState.BLOCKED,
    (GoalItemState.BLOCKED, "done"): GoalItemState.DONE,
    (GoalItemState.BLOCKED, "requeue"): GoalItemState.QUEUED,
}


def ticket_transition(current: TicketState | str, trigger: str) -> TicketState:
    key = (TicketState(current), trigger)
    try:
        return _TICKET_TRANSITIONS[key]
    except KeyError as exc:
        raise IllegalTransition(str(current), trigger) from exc


def assignment_transition(
    current: AssignmentState | str, trigger: str
) -> AssignmentState:
    key = (AssignmentState(current), trigger)
    try:
        return _ASSIGNMENT_TRANSITIONS[key]
    except KeyError as exc:
        raise IllegalTransition(str(current), trigger) from exc


def goal_transition(current: GoalState | str, trigger: str) -> GoalState:
    key = (GoalState(current), trigger)
    try:
        return _GOAL_TRANSITIONS[key]
    except KeyError as exc:
        raise IllegalTransition(str(current), trigger) from exc


def goal_item_transition(
    current: GoalItemState | str, trigger: str
) -> GoalItemState:
    key = (GoalItemState(current), trigger)
    try:
        return _GOAL_ITEM_TRANSITIONS[key]
    except KeyError as exc:
        raise IllegalTransition(str(current), trigger) from exc


def report_effect(kind: ReportKind | str) -> tuple[TicketStage, str | None, bool]:
    """Return (ticket_stage, ticket_outcome, assignment_ends) for a report.

    A progress report keeps the assignment running; every other report ends the
    current assignment. ``ready`` hands the work back for review: the Ticket only
    ends once its pull request is merged or closed, or when it has no pull request
    at all (the service layer decides which).
    """
    value = ReportKind(kind)
    if value is ReportKind.PROGRESS:
        return TicketStage.WORKING, None, False
    if value is ReportKind.WAITING:
        return TicketStage.IDLE, None, True
    if value is ReportKind.READY:
        return TicketStage.PERSON_REVIEW, None, True
    if value is ReportKind.BLOCKED:
        return TicketStage.PERSON_BLOCKED, None, True
    if value is ReportKind.FAILED:
        return TicketStage.PERSON_FAILED, None, True
    return TicketStage.ENDED, "dropped", True
