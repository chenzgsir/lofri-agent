from __future__ import annotations

import pytest

from lofri.percentage import clamp_percentage


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (-10, 0),
        (0, 0),
        (50, 50),
        (99, 99),
        (100, 100),
        (101, 100),
        (250, 100),
        (1000, 100),
    ],
    ids=["negative", "zero", "midpoint", "upper-in-range", "100", "101", "250", "1000"],
)
def test_clamp_percentage(value: int, expected: int) -> None:
    assert clamp_percentage(value) == expected
