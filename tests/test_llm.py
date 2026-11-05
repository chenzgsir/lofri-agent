from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from lofri.llm.client import (
    LLMError,
    OpenAIChatClient,
    ScriptedLLM,
    default_demo_script,
)


def _fake_completion() -> Any:
    tool_call = SimpleNamespace(
        id="call_1",
        function=SimpleNamespace(
            name="fs.write",
            arguments='{"path":"a.txt","content":"hi"}',
        ),
    )
    message = SimpleNamespace(role="assistant", content=None, tool_calls=[tool_call])
    choice = SimpleNamespace(message=message, finish_reason="tool_calls")
    usage = SimpleNamespace(prompt_tokens=3, completion_tokens=4, total_tokens=7)
    return SimpleNamespace(choices=[choice], usage=usage)


class _FakeOpenAI:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

        def create(**kwargs: Any) -> Any:
            self.requests.append(kwargs)
            return _fake_completion()

        self.chat = SimpleNamespace(completions=SimpleNamespace(create=create))


def test_openai_client_parses_tool_calls_and_usage() -> None:
    sdk = _FakeOpenAI()
    client = OpenAIChatClient(
        base_url="https://llm.test/v1",
        api_key="test-key",
        model="mock-model",
        client=sdk,
    )
    response = client.chat(
        [{"role": "user", "content": "write a file"}],
        [{"type": "function", "function": {"name": "fs.write", "parameters": {}}}],
    )
    assert sdk.requests[0]["model"] == "mock-model"
    assert sdk.requests[0]["tool_choice"] == "auto"
    assert response.message["tool_calls"][0]["function"]["name"] == "fs.write"
    assert response.message["tool_calls"][0]["id"] == "call_1"
    assert response.usage.total_tokens == 7
    assert response.finish_reason == "tool_calls"
    assert response.latency_ms >= 0


def test_scripted_llm_advances_by_assistant_history() -> None:
    llm = ScriptedLLM(default_demo_script())
    first = llm.chat([{"role": "user", "content": "go"}], [])
    assert first.message["tool_calls"][0]["function"]["name"] == "fs.write"

    history = [
        {"role": "user", "content": "go"},
        {"role": "assistant", "tool_calls": first.message["tool_calls"]},
        {"role": "tool", "tool_call_id": "call_write_demo", "content": "{}"},
    ]
    second = llm.chat(history, [])
    assert second.message["tool_calls"][0]["function"]["name"] == "finish"


def test_scripted_llm_exhausted_raises() -> None:
    llm = ScriptedLLM(default_demo_script())
    with pytest.raises(LLMError):
        llm.chat(
            [
                {"role": "assistant", "content": "a"},
                {"role": "assistant", "content": "b"},
            ],
            [],
        )
