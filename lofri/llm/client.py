"""LLM layer: OpenAI-compatible client plus a deterministic scripted double.

The worker never sees credentials: it asks the supervisor for ``llm.chat`` and
the supervisor owns the client. ``ScriptedLLM`` keeps demos/tests offline and
deterministic; ``OpenAIChatClient`` covers Ollama / vLLM / DeepSeek / OpenAI.
"""

from __future__ import annotations

import copy
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from lofri.config import Settings
from lofri.errors import ConfigError, LofriError


class LLMError(LofriError):
    pass


@dataclass(slots=True)
class LLMUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0

    @classmethod
    def from_openai(cls, usage: Any) -> LLMUsage:
        if usage is None:
            return cls()
        return cls(
            prompt_tokens=int(getattr(usage, "prompt_tokens", 0) or 0),
            completion_tokens=int(getattr(usage, "completion_tokens", 0) or 0),
            total_tokens=int(getattr(usage, "total_tokens", 0) or 0),
        )


@dataclass(slots=True)
class LLMResponse:
    message: dict[str, Any]
    usage: LLMUsage = field(default_factory=LLMUsage)
    finish_reason: str | None = None
    latency_ms: int = 0


class LLMClient(Protocol):
    name: str
    model: str

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse: ...


class ScriptedLLM:
    """Replays a fixed list of assistant turns, keyed by assistant-message count.

    Keying by history (instead of call count) makes resume-after-crash
    deterministic: a restarted worker that already persisted one assistant turn
    continues at the next scripted response.
    """

    name = "scripted"

    def __init__(self, responses: list[LLMResponse], *, model: str = "scripted-demo") -> None:
        if not responses:
            raise LLMError("ScriptedLLM requires at least one response")
        self._responses = copy.deepcopy(responses)
        self.model = model
        self.calls = 0

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        del tools
        self.calls += 1
        assistant_turns = sum(1 for message in messages if message.get("role") == "assistant")
        if assistant_turns >= len(self._responses):
            raise LLMError(
                f"scripted LLM exhausted after {assistant_turns} assistant turns"
            )
        return copy.deepcopy(self._responses[assistant_turns])


class OpenAIChatClient:
    """Thin adapter over the official ``openai`` SDK (chat completions)."""

    name = "openai_compat"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None,
        model: str,
        timeout_s: float = 60.0,
        client: Any | None = None,
    ) -> None:
        self.model = model
        if client is not None:
            self._client = client
            return
        from openai import OpenAI

        self._client = OpenAI(
            base_url=base_url,
            api_key=api_key or "not-needed",
            timeout=timeout_s,
        )

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        started = time.monotonic()
        kwargs: dict[str, Any] = {"model": self.model, "messages": messages}
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        try:
            completion = self._client.chat.completions.create(**kwargs)
        except Exception as exc:  # SDK raises many transport/model errors
            raise LLMError(f"LLM request failed: {type(exc).__name__}: {exc}") from exc

        choice = completion.choices[0]
        message = choice.message
        assistant: dict[str, Any] = {
            "role": "assistant",
            "content": message.content or None,
        }
        tool_calls: list[dict[str, Any]] = []
        for call in message.tool_calls or []:
            tool_calls.append(
                {
                    "id": call.id,
                    "type": "function",
                    "function": {
                        "name": call.function.name,
                        "arguments": call.function.arguments,
                    },
                }
            )
        if tool_calls:
            assistant["tool_calls"] = tool_calls
        latency_ms = int((time.monotonic() - started) * 1000)
        return LLMResponse(
            message=assistant,
            usage=LLMUsage.from_openai(completion.usage),
            finish_reason=choice.finish_reason,
            latency_ms=latency_ms,
        )


def default_demo_script() -> list[LLMResponse]:
    """Deterministic 2-turn agent used by `lofri demo` and CLI tests."""
    return [
        LLMResponse(
            message={
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_write_demo",
                        "type": "function",
                        "function": {
                            "name": "fs.write",
                            "arguments": '{"path": "hello.txt", '
                            '"content": "written by lofri agent\\n"}',
                        },
                    }
                ],
            },
            usage=LLMUsage(prompt_tokens=20, completion_tokens=12, total_tokens=32),
            finish_reason="tool_calls",
            latency_ms=5,
        ),
        LLMResponse(
            message={
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_finish_demo",
                        "type": "function",
                        "function": {
                            "name": "finish",
                            "arguments": '{"summary": "wrote hello.txt via agent loop"}',
                        },
                    }
                ],
            },
            usage=LLMUsage(prompt_tokens=40, completion_tokens=10, total_tokens=50),
            finish_reason="tool_calls",
            latency_ms=5,
        ),
    ]


def build_llm(settings: Settings) -> LLMClient:
    provider = settings.llm_provider.lower()
    if provider == "scripted":
        return ScriptedLLM(default_demo_script(), model=settings.llm_model)
    if provider == "auto":
        if not settings.llm_base_url:
            raise ConfigError(
                "no LLM configured: set LOFRI_LLM_BASE_URL (and LOFRI_LLM_MODEL), "
                "or use LOFRI_LLM_PROVIDER=scripted for offline demo"
            )
        return OpenAIChatClient(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            model=settings.llm_model,
            timeout_s=settings.llm_timeout_s,
        )
    if provider == "openai":
        if not settings.llm_base_url:
            raise ConfigError("LOFRI_LLM_PROVIDER=openai requires LOFRI_LLM_BASE_URL")
        return OpenAIChatClient(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            model=settings.llm_model,
            timeout_s=settings.llm_timeout_s,
        )
    raise ConfigError(f"unknown LOFRI_LLM_PROVIDER: {settings.llm_provider!r}")
