from __future__ import annotations

import copy
import os
import sys
from pathlib import Path
from typing import Any

from lofri.context import (
    TOOL_RESULT_UNAVAILABLE,
    estimate_tokens,
    sanitize_messages,
    trim_messages,
)
from lofri.sandbox import LocalSandbox


def test_estimate_tokens_counts_tool_schemas() -> None:
    messages = [{"role": "user", "content": "x" * 4000}]
    tools = [{"function": {"name": "fs_read", "description": "y" * 4000}}]
    assert estimate_tokens(messages) == 1000
    assert estimate_tokens(messages, tools) > estimate_tokens(messages)
    assert estimate_tokens([]) == 0


def test_trim_messages_keeps_head_and_tail() -> None:
    messages = [{"role": "user", "content": "goal"}]
    for index in range(20):
        messages.append({"role": "tool", "content": f"tool-{index}-" + "x" * 5000})
    trimmed, changed = trim_messages(messages, max_chars=20_000)
    assert changed is True
    assert trimmed[0]["content"] == "goal"
    assert trimmed[-1]["role"] == "tool"
    assert len(trimmed) < len(messages)
    assert any("truncated" in (item.get("content") or "") for item in trimmed)


def test_trim_messages_noop_when_small() -> None:
    messages = [{"role": "user", "content": "goal"}, {"role": "assistant", "content": "ok"}]
    trimmed, changed = trim_messages(messages, max_chars=1000)
    assert changed is False
    assert trimmed == messages


def test_sanitize_messages_drops_empty_assistants() -> None:
    messages = [
        {"role": "user", "content": "goal"},
        {"role": "assistant", "content": None},
        {"role": "assistant", "content": ""},
        {"role": "assistant", "content": "ok"},
    ]
    assert sanitize_messages(messages) == [messages[0], messages[-1]]


def test_sanitize_messages_drops_orphan_tool_results() -> None:
    messages = [
        {"role": "user", "content": "goal"},
        {"role": "tool", "tool_call_id": "orphan", "content": "stale"},
        {"role": "assistant", "content": "ok"},
    ]
    assert sanitize_messages(messages) == [messages[0], messages[-1]]


def test_sanitize_messages_synthesizes_missing_results() -> None:
    messages = [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [{"id": "call_missing", "function": {"name": "fs_read"}}],
        },
        {"role": "user", "content": "continue"},
    ]
    result = sanitize_messages(messages)
    assert result[1] == {
        "role": "tool",
        "tool_call_id": "call_missing",
        "content": TOOL_RESULT_UNAVAILABLE,
    }
    assert result[-1] == messages[-1]


def test_sanitize_messages_does_not_mutate_input() -> None:
    messages = [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [{"id": "call_missing", "function": {"name": "fs_read"}}],
        }
    ]
    original = copy.deepcopy(messages)
    sanitize_messages(messages)
    assert messages == original


def test_sanitize_messages_keeps_complete_tool_pairs() -> None:
    messages = [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [{"id": "call_kept", "function": {"name": "fs_read"}}],
        },
        {"role": "tool", "tool_call_id": "call_kept", "content": "data"},
        {"role": "assistant", "content": "ok"},
    ]
    assert sanitize_messages(messages) == messages


def test_sanitize_messages_fills_only_missing_results_in_parallel_calls() -> None:
    messages = [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": "call_first", "function": {"name": "fs_read"}},
                {"id": "call_second", "function": {"name": "fs_read"}},
            ],
        },
        {"role": "tool", "tool_call_id": "call_first", "content": "first result"},
        {"role": "assistant", "content": "continue"},
    ]
    result = sanitize_messages(messages)
    assert result[1] == messages[1]
    assert result[2] == {
        "role": "tool",
        "tool_call_id": "call_second",
        "content": TOOL_RESULT_UNAVAILABLE,
    }
    assert result[3] == messages[2]


def test_trim_then_sanitize_produces_valid_tool_pairings() -> None:
    def is_valid(history: list[dict[str, Any]]) -> bool:
        pending = {
            call["id"]
            for message in history
            if message.get("role") == "assistant"
            for call in message.get("tool_calls", [])
        }
        for message in history:
            if message.get("role") != "tool":
                continue
            if message.get("tool_call_id") not in pending:
                return False
            pending.remove(message["tool_call_id"])
        return not pending

    messages = [{"role": "user", "content": "goal"}]
    for index in range(12):
        messages.extend(
            [
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {"id": f"call_{index}", "function": {"name": "fs_read"}}
                    ],
                },
                {
                    "role": "tool",
                    "tool_call_id": f"call_{index}",
                    "content": "x" * 4000,
                },
            ]
        )
    trimmed, changed = trim_messages(messages, max_chars=20_000)
    assert changed is True
    result = sanitize_messages(trimmed)
    assert is_valid(result)


def test_local_sandbox_strips_virtualenv(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("VIRTUAL_ENV", "E:\\wrong-venv")
    result = LocalSandbox().run(
        [sys.executable, "-c", "import os; print(os.environ.get('VIRTUAL_ENV'))"],
        cwd=tmp_path,
        timeout_s=20,
    )
    assert result["ok"] is True
    assert "wrong-venv" not in result["stdout"]
    assert os.environ.get("VIRTUAL_ENV") == "E:\\wrong-venv"
