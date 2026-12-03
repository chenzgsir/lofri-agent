from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import Any

import pytest

from lofri.llm.client import (
    AnthropicChatClient,
    AzureOpenAIClient,
    LLMError,
    LLMTransientError,
    OpenAIChatClient,
    ScriptedLLM,
    default_demo_script,
)


def _fake_completion() -> Any:
    tool_call = SimpleNamespace(
        id="call_1",
        function=SimpleNamespace(
            name="fs_write",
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
        [{"type": "function", "function": {"name": "fs_write", "parameters": {}}}],
    )
    assert sdk.requests[0]["model"] == "mock-model"
    assert sdk.requests[0]["tool_choice"] == "auto"
    assert response.message["tool_calls"][0]["function"]["name"] == "fs_write"
    assert response.message["tool_calls"][0]["id"] == "call_1"
    assert response.usage.total_tokens == 7
    assert response.finish_reason == "tool_calls"
    assert response.latency_ms >= 0


def test_openai_client_disables_sdk_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def factory(**kwargs: Any) -> _FakeOpenAI:
        captured.update(kwargs)
        return _FakeOpenAI()

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=factory))
    OpenAIChatClient(
        base_url="https://llm.test/v1",
        api_key="test-key",
        model="mock-model",
        timeout_s=17.0,
    )

    assert captured["max_retries"] == 0
    assert captured["timeout"] == 17.0


def test_azure_client_disables_sdk_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def factory(**kwargs: Any) -> _FakeOpenAI:
        captured.update(kwargs)
        return _FakeOpenAI()

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(AzureOpenAI=factory))
    AzureOpenAIClient(
        endpoint="https://azure.test",
        api_key="test-key",
        api_version="2024-10-21",
        model="mock-model",
    )

    assert captured["max_retries"] == 0


def test_anthropic_client_disables_sdk_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def factory(**kwargs: Any) -> Any:
        captured.update(kwargs)
        return SimpleNamespace(messages=_FakeAnthropicMessages())

    monkeypatch.setitem(sys.modules, "anthropic", SimpleNamespace(Anthropic=factory))
    AnthropicChatClient(
        base_url="https://api.anthropic.test",
        api_key="test-key",
        model="mock-model",
        timeout_s=17.0,
    )

    assert captured["max_retries"] == 0
    assert captured["timeout"] == 17.0


def test_openai_client_keeps_outer_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    class APIConnectionError(Exception):
        pass

    requests = 0
    delays: list[float] = []

    def create(**kwargs: Any) -> Any:
        nonlocal requests
        requests += 1
        if requests < 3:
            raise APIConnectionError("temporary connection failure")
        return _fake_completion()

    monkeypatch.setattr("lofri.llm.client.time.sleep", delays.append)
    client = OpenAIChatClient(
        base_url="https://llm.test/v1",
        api_key="test-key",
        model="mock-model",
        client=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))),
    )

    response = client.chat([{"role": "user", "content": "retry"}], [])

    assert requests == 3
    assert delays == [2.0, 4.0]
    assert response.usage.total_tokens == 7


@pytest.mark.parametrize("adapter", ["openai", "anthropic"])
@pytest.mark.parametrize(
    ("error", "status_code"),
    [
        (type("APITimeoutError", (Exception,), {}), None),
        (type("RateLimitError", (Exception,), {"status_code": 429}), 429),
        (type("InternalServerError", (Exception,), {"status": 503}), 503),
        (TimeoutError("timed out"), None),
    ],
)
def test_adapters_preserve_transient_error_type(
    adapter: str,
    error: type[Exception] | Exception,
    status_code: int | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests = 0
    delays: list[float] = []

    def create(**kwargs: Any) -> Any:
        del kwargs
        nonlocal requests
        requests += 1
        raise error() if isinstance(error, type) else error

    monkeypatch.setattr("lofri.llm.client.time.sleep", delays.append)
    if adapter == "openai":
        client = OpenAIChatClient(
            base_url="https://llm.test/v1",
            api_key="test-key",
            model="mock-model",
            client=SimpleNamespace(
                chat=SimpleNamespace(completions=SimpleNamespace(create=create))
            ),
        )
    else:
        client = AnthropicChatClient(
            base_url="https://llm.test/v1",
            api_key="test-key",
            model="mock-model",
            client=SimpleNamespace(messages=SimpleNamespace(create=create)),
        )

    with pytest.raises(LLMTransientError) as excinfo:
        client.chat([{"role": "user", "content": "retry"}], [])

    assert requests == 3
    assert delays == [2.0, 4.0]
    assert excinfo.value.status_code == status_code
    cause_name = error.__name__ if isinstance(error, type) else type(error).__name__
    assert excinfo.value.cause_type == cause_name
    assert excinfo.value.attempts == 3


@pytest.mark.parametrize("status_code", [400, 401, 403, 422])
def test_openai_client_does_not_classify_client_errors_as_transient(
    status_code: int,
) -> None:
    error_type = type("ClientError", (Exception,), {"status_code": status_code})
    requests = 0

    def create(**kwargs: Any) -> Any:
        del kwargs
        nonlocal requests
        requests += 1
        raise error_type("invalid request")

    client = OpenAIChatClient(
        base_url="https://llm.test/v1",
        api_key="test-key",
        model="mock-model",
        client=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))),
    )

    with pytest.raises(LLMError) as excinfo:
        client.chat([{"role": "user", "content": "fail"}], [])

    assert not isinstance(excinfo.value, LLMTransientError)
    assert requests == 1


def test_scripted_llm_advances_by_assistant_history() -> None:
    llm = ScriptedLLM(default_demo_script())
    first = llm.chat([{"role": "user", "content": "go"}], [])
    assert first.message["tool_calls"][0]["function"]["name"] == "fs_write"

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


class _FakeAnthropicMessages:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.requests.append(kwargs)
        return SimpleNamespace(
            content=[
                SimpleNamespace(type="text", text="hello"),
                SimpleNamespace(
                    type="tool_use", id="toolu_1", name="fs_write", input={"path": "a"}
                ),
            ],
            usage=SimpleNamespace(input_tokens=5, output_tokens=6),
            stop_reason="tool_use",
        )


def test_anthropic_adapter_converts_messages_tools_and_response() -> None:
    messages_api = _FakeAnthropicMessages()
    client = AnthropicChatClient(
        base_url="https://api.anthropic.test",
        api_key="sk-test",
        model="claude-test",
        max_tokens=2048,
        client=SimpleNamespace(messages=messages_api),
    )
    response = client.chat(
        [
            {"role": "system", "content": "you are helpful"},
            {"role": "user", "content": "do it"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "fs_write", "arguments": '{"path":"x"}'},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_1", "content": "ok"},
        ],
        [
            {
                "type": "function",
                "function": {
                    "name": "fs_write",
                    "description": "write",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        ],
    )
    request = messages_api.requests[0]
    assert request["system"] == "you are helpful"
    assert request["max_tokens"] == 2048
    assert request["tools"][0]["input_schema"] == {"type": "object", "properties": {}}
    assert request["messages"][0]["role"] == "user"
    assert request["messages"][1]["content"][0]["type"] == "tool_use"
    assert request["messages"][2]["content"][0]["type"] == "tool_result"

    assert response.message["content"] == "hello"
    assert response.message["tool_calls"][0]["function"]["name"] == "fs_write"
    assert response.message["tool_calls"][0]["function"]["arguments"] == '{"path": "a"}'
    assert response.usage.total_tokens == 11
    assert response.finish_reason == "tool_use"
