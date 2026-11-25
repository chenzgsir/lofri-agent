"""Small numeric helpers."""

from __future__ import annotations


def clamp_percentage(value: int) -> int:
    """Clamp an integer percentage to the inclusive range 0..100."""
    return max(0, min(value, 100))
