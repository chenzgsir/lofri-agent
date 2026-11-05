from __future__ import annotations

import time

from lofri.ids import id_timestamp_ms, new_id


def test_ids_are_unique_and_prefixed() -> None:
    ids = [new_id("th") for _ in range(1000)]
    assert len(set(ids)) == 1000
    assert all(value.startswith("th_") for value in ids)
    assert all(len(value) == len("th_") + 26 for value in ids)


def test_ids_are_time_sortable() -> None:
    first = new_id("evt")
    time.sleep(0.01)
    second = new_id("evt")
    assert id_timestamp_ms(first) < id_timestamp_ms(second)
    assert first < second


def test_invalid_prefix_rejected() -> None:
    try:
        new_id("bad_prefix")
    except ValueError:
        return
    raise AssertionError("expected ValueError")
