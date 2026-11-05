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


class IllegalTransition(LofriError):
    def __init__(self, current: str, trigger: str) -> None:
        super().__init__(f"illegal transition: {current} --[{trigger}]--> ?")
        self.current = current
        self.trigger = trigger


class LeaseError(LofriError):
    pass


class SimulatedCrash(LofriError):
    """Raised by the fake runner to emulate a hard kill at a given step."""
