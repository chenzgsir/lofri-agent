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
        super().__init__(
            f"worker process died (exit code {exit_code}); the thread stays RUNNING,"
            " run `lofri recover --force` to requeue it from the last checkpoint"
        )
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


class WorkerBudgetExceeded(WorkerError):
    """Token/cost/wall-clock budget reached: suspend for a top-up, never retry."""

    def __init__(
        self,
        reason: str,
        *,
        projected_tokens: int | None = None,
        projected_usd: float | None = None,
    ) -> None:
        super().__init__(reason)
        self.reason = reason
        self.projected_tokens = projected_tokens
        self.projected_usd = projected_usd

