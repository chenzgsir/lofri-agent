from __future__ import annotations

import os
import sys
from pathlib import Path

from lofri.context import trim_messages
from lofri.sandbox import LocalSandbox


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


def test_trim_keeps_recent_tool_message() -> None:
    messages = [{"role": "user", "content": "goal"}]
    for index in range(20):
        messages.append({"role": "tool", "content": f"tool-{index}-" + "x" * 5000})
    trimmed, changed = trim_messages(messages, max_chars=20_000)
    assert changed is True
    assert trimmed[0]["content"] == "goal"
    assert trimmed[-1]["content"].startswith("tool-19-")
