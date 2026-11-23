"""LLM context trimming: keep the agent inside a bounded context window."""

from __future__ import annotations

import json
from typing import Any

# Rough character budget; DeepSeek v4 context is large, but agent loops should
# not let tool output grow without bound. 120k chars ~= 30k tokens.
DEFAULT_MAX_CHARS = 120_000
MAX_TOOL_CHARS = 8_000
MIN_TAIL_MESSAGES = 6
CHARS_PER_TOKEN = 4


def estimate_tokens(
    messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None
) -> int:
    """Approximate prompt size before paying for a call; the vendor's count rules."""
    chars = sum(_size(message) for message in messages)
    if tools:
        chars += len(json.dumps(tools, ensure_ascii=False))
    return chars // CHARS_PER_TOKEN


def _size(message: dict[str, Any]) -> int:
    size = len(str(message.get("content") or ""))
    tool_calls = message.get("tool_calls")
    if tool_calls:
        size += len(json.dumps(tool_calls, ensure_ascii=False))
    return size


def trim_messages(
    messages: list[dict[str, Any]],
    *,
    max_chars: int = DEFAULT_MAX_CHARS,
) -> tuple[list[dict[str, Any]], bool]:
    """Return (messages, trimmed). Preserves the first user turn and recent tail."""
    if not messages:
        return [], False
    result: list[dict[str, Any]] = []
    for message in messages:
        item = dict(message)
        if item.get("role") == "tool" and item.get("content"):
            text = str(item["content"])
            if len(text) > MAX_TOOL_CHARS:
                item["content"] = (
                    text[:MAX_TOOL_CHARS] + "\n…[tool output truncated by Lofri context budget]"
                )
        result.append(item)
    total = sum(_size(message) for message in result)
    if total <= max_chars:
        return result, False

    head = result[:1]
    tail = result[1:]
    while len(tail) > MIN_TAIL_MESSAGES and total > max_chars:
        removed = tail.pop(0)
        total -= _size(removed)
    # Last resort: truncate remaining large tool outputs harder.
    for item in tail:
        if total <= max_chars:
            break
        if item.get("role") == "tool" and item.get("content") and len(item["content"]) > 2000:
            excess = len(item["content"]) - 2000
            item["content"] = item["content"][:2000] + "\n…[truncated]"
            total -= excess
    return head + tail, True
