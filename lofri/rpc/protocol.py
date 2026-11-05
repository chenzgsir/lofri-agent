"""Newline-delimited JSON RPC shared by the supervisor and worker processes.

Framing: one JSON object per line, UTF-8, ``\\n`` terminated.
Parent -> child: ``{"t": "ping"}`` / ``{"t": "res", "id": n, "ok": true, "result": {...}}``
Child -> parent: ``{"t": "hello"}`` / ``{"t": "req", "id": n, "method": "...", "params": {...}}`` /
                 ``{"t": "pong"}`` / ``{"t": "bye"}``
"""

from __future__ import annotations

import json
from typing import IO, Any

from lofri.errors import RpcError


def encode(message: dict[str, Any]) -> str:
    return json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n"


def send(stream: IO[str], message: dict[str, Any]) -> None:
    stream.write(encode(message))
    stream.flush()


def read(stream: IO[str]) -> dict[str, Any] | None:
    line = stream.readline()
    if not line:
        return None
    try:
        message = json.loads(line)
    except json.JSONDecodeError as exc:
        raise RpcError(f"invalid JSON frame: {line[:200]!r}") from exc
    if not isinstance(message, dict):
        raise RpcError(f"frame must be an object: {message!r}")
    return message
