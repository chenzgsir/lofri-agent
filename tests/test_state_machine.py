from __future__ import annotations

import pytest

from lofri.errors import IllegalTransition
from lofri.service.state_machine import ThreadStatus, can_transition, is_terminal, next_status


@pytest.mark.parametrize(
    ("current", "trigger", "expected"),
    [
        (ThreadStatus.PENDING, "claim", ThreadStatus.RUNNING),
        (ThreadStatus.PENDING, "cancel", ThreadStatus.CANCELLED),
        (ThreadStatus.RUNNING, "approval_required", ThreadStatus.WAITING_APPROVAL),
        (ThreadStatus.RUNNING, "input_required", ThreadStatus.WAITING_INPUT),
        (ThreadStatus.RUNNING, "suspend", ThreadStatus.SUSPENDED),
        (ThreadStatus.RUNNING, "complete", ThreadStatus.COMPLETED),
        (ThreadStatus.RUNNING, "fail", ThreadStatus.FAILED),
        (ThreadStatus.RUNNING, "recover", ThreadStatus.PENDING),
        (ThreadStatus.WAITING_APPROVAL, "approve", ThreadStatus.RUNNING),
        (ThreadStatus.WAITING_APPROVAL, "reject", ThreadStatus.RUNNING),
        (ThreadStatus.WAITING_INPUT, "user_message", ThreadStatus.RUNNING),
        (ThreadStatus.SUSPENDED, "resume", ThreadStatus.PENDING),
    ],
)
def test_legal_transitions(current: ThreadStatus, trigger: str, expected: ThreadStatus) -> None:
    assert next_status(current, trigger) is expected
    assert can_transition(current, trigger)


@pytest.mark.parametrize(
    ("current", "trigger"),
    [
        (ThreadStatus.PENDING, "complete"),
        (ThreadStatus.COMPLETED, "claim"),
        (ThreadStatus.COMPLETED, "cancel"),
        (ThreadStatus.WAITING_APPROVAL, "complete"),
        (ThreadStatus.SUSPENDED, "claim"),
    ],
)
def test_illegal_transitions(current: ThreadStatus, trigger: str) -> None:
    assert not can_transition(current, trigger)
    with pytest.raises(IllegalTransition):
        next_status(current, trigger)


def test_terminal_states() -> None:
    assert is_terminal(ThreadStatus.COMPLETED)
    assert is_terminal(ThreadStatus.FAILED)
    assert is_terminal(ThreadStatus.CANCELLED)
    assert not is_terminal(ThreadStatus.RUNNING)
