"""Domain errors."""

from __future__ import annotations


class LofriError(Exception):
    """Base class for expected Lofri errors."""


class ConfigError(LofriError):
    pass


class NotFoundError(LofriError):
    pass


class ConflictError(LofriError):
    pass


class CapabilityError(LofriError):
    """A required tool or artifact capability is unavailable."""


class IllegalTransition(LofriError):
    def __init__(self, current: str, trigger: str) -> None:
        super().__init__(f"illegal transition: {current} --[{trigger}]--> ?")
        self.current = current
        self.trigger = trigger


class LeaseError(LofriError):
    pass


class SimulatedCrash(LofriError):
    """Raised by the fake runner to emulate a hard kill at a given step."""


class RpcError(LofriError):
    """Malformed or failed RPC exchange."""


class WorkerError(LofriError):
    """Worker process failed in a way that leaves the thread recoverable."""


class WorkerCrashed(WorkerError):
    def __init__(self, exit_code: int, stderr_tail: str = "") -> None:
        super().__init__(f"worker crashed with exit code {exit_code}")
        self.exit_code = exit_code
        self.stderr_tail = stderr_tail


class WorkerTimeout(WorkerError):
    def __init__(self, timeout_s: float) -> None:
        super().__init__(f"worker inactive for more than {timeout_s:.1f}s")
        self.timeout_s = timeout_s


class LeaseLost(WorkerError):
    """The supervisor no longer owns the thread lease."""


class WorkerParked(WorkerError):
    """Worker stopped because a risky tool call needs a human decision."""

    def __init__(self, approval_id: str) -> None:
        super().__init__(f"worker parked for approval {approval_id}")
        self.approval_id = approval_id

