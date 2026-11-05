"""Sortable, prefixed identifiers.

Layout: 48-bit millisecond timestamp + 80-bit randomness, encoded as 26
Crockford base32 characters. Lexicographic order matches creation order for
different milliseconds, which keeps SQLite cursors and event ordering simple.
"""

from __future__ import annotations

import os
import time

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford base32 (no I, L, O, U)
_ID_BYTES = 16
_ID_CHARS = 26


def _encode_base32(data: bytes) -> str:
    value = int.from_bytes(data, "big")
    chars = []
    for _ in range(_ID_CHARS):
        chars.append(ALPHABET[value & 0x1F])
        value >>= 5
    return "".join(reversed(chars))


def new_id(prefix: str) -> str:
    """Return a new sortable identifier such as ``th_01J...``."""
    if not prefix or "_" in prefix:
        raise ValueError(f"invalid id prefix: {prefix!r}")
    millis = int(time.time() * 1000) & ((1 << 48) - 1)
    randomness = int.from_bytes(os.urandom(10), "big")
    payload = (millis << 80) | randomness
    return f"{prefix}_{_encode_base32(payload.to_bytes(_ID_BYTES, 'big'))}"


def id_timestamp_ms(value: str) -> int:
    """Decode the millisecond component of an id (for tests/diagnostics)."""
    raw = value.split("_", 1)[1]
    if len(raw) != _ID_CHARS:
        raise ValueError(f"invalid id: {value!r}")
    number = 0
    for char in raw:
        number = (number << 5) | ALPHABET.index(char)
    return (number >> 80) & ((1 << 48) - 1)
