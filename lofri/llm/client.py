"""LLM adapters: OpenAI-compatible, Anthropic Messages, Azure OpenAI, Scripted.

Protocol normalization is deliberately thin and explicit: the worker only sees
OpenAI-style messages/tool calls; adapters translate to each vendor's wire
format. Credentials stay in the parent process (the supervisor owns clients).
"""

from __future__ import annotations

import copy
import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

from lofri.config import Settings
from lofri.errors import ConfigError, LofriError
from lofri.llm.registry import (
    AZURE_API_VERSION_DEFAULT,
    ResolvedConfig,
    resolve_config,
)


class LLMError(LofriError):
    pass


class LLMTransientError(LLMError):
    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        cause_type: str = "",
        attempts: int = 1,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.cause_type = cause_type
        self.attempts = attempts


_RETRYABLE_EXCEPTIONS = {
    "RateLimitError",
    "APIConnectionError",
    "APITimeoutError",
    "InternalServerError",
    "OverloadedError",
}


def _is_retryable(exc: Exception) -> bool:
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True
    if type(exc).__name__ in _RETRYABLE_EXCEPTIONS:
        return True
    status = getattr(exc, "status_code", None) or getattr(exc, "status", None)
    return isinstance(status, int) and (status == 429 or status >= 500)


def _wrap_llm_error(prefix: str, exc: Exception) -> LLMError:
    status = getattr(exc, "status_code", None) or getattr(exc, "status", None)
    status_code = status if isinstance(status, int) else None
    cause_type = type(exc).__name__
    message = f"{prefix}: {cause_type}: {exc}"
    if _is_retryable(exc):
        return LLMTransientError(
            message,
            status_code=status_code,
            cause_type=cause_type,
            attempts=3,
        )
    return LLMError(message)


def _call_with_retry(fn: Any, *, attempts: int = 3, base_delay: float = 2.0) -> Any:
    for attempt in range(attempts):
        try:
            return fn()
        except Exception as exc:
            if attempt == attempts - 1 or not _is_retryable(exc):
                raise
            time.sleep(base_delay * (2**attempt))


@dataclass(slots=True)
class LLMUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0

    @classmethod
    def from_openai(cls, usage: Any) -> LLMUsage:
        if usage is None:
            return cls()
        prompt = int(getattr(usage, "prompt_tokens", 0) or 0)
        completion = int(getattr(usage, "completion_tokens", 0) or 0)
        total = int(getattr(usage, "total_tokens", 0) or (prompt + completion))
        return cls(prompt_tokens=prompt, completion_tokens=completion, total_tokens=total)

    @classmethod
    def from_anthropic(cls, usage: Any) -> LLMUsage:
        if usage is None:
            return cls()
        prompt = int(getattr(usage, "input_tokens", 0) or 0)
        completion = int(getattr(usage, "output_tokens", 0) or 0)
        return cls(
            prompt_tokens=prompt,
            completion_tokens=completion,
            total_tokens=prompt + completion,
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
    """Replays fixed assistant turns, keyed by assistant-message count.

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
            raise LLMError(f"scripted LLM exhausted after {assistant_turns} assistant turns")
        return copy.deepcopy(self._responses[assistant_turns])


def _parse_openai_completion(completion: Any) -> LLMResponse:
    choice = completion.choices[0]
    message = choice.message
    assistant: dict[str, Any] = {"role": "assistant", "content": message.content or None}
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
    return LLMResponse(
        message=assistant,
        usage=LLMUsage.from_openai(getattr(completion, "usage", None)),
        finish_reason=getattr(choice, "finish_reason", None),
    )


class OpenAIChatClient:
    """Official ``openai`` SDK against any OpenAI-compatible endpoint."""

    name = "openai_compat"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None,
        model: str,
        timeout_s: float = 60.0,
        headers: dict[str, str] | None = None,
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
            max_retries=0,
            default_headers=headers or None,
        )

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        started = time.monotonic()
        kwargs: dict[str, Any] = {"model": self.model, "messages": messages}
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        try:
            completion = _call_with_retry(lambda: self._client.chat.completions.create(**kwargs))
        except Exception as exc:
            raise _wrap_llm_error("LLM request failed", exc) from exc
        response = _parse_openai_completion(completion)
        response.latency_ms = int((time.monotonic() - started) * 1000)
        return response


class AzureOpenAIClient(OpenAIChatClient):
    """Azure OpenAI uses the same response shape with deployment-based routing."""

    name = "azure_openai"

    def __init__(
        self,
        *,
        endpoint: str,
        api_key: str,
        api_version: str,
        model: str,
        client: Any | None = None,
    ) -> None:
        self.model = model
        if client is not None:
            self._client = client
            return
        from openai import AzureOpenAI

        self._client = AzureOpenAI(
            azure_endpoint=endpoint,
            api_key=api_key,
            api_version=api_version,
            max_retries=0,
        )


def _loads_arguments(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return {"_raw": raw}
    return value if isinstance(value, dict) else {"_value": value}


def _to_anthropic_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    converted = []
    for tool in tools:
        function = tool.get("function") or {}
        converted.append(
            {
                "name": function.get("name", ""),
                "description": function.get("description", ""),
                "input_schema": function.get("parameters") or {"type": "object", "properties": {}},
            }
        )
    return converted


def _to_anthropic_messages(
    messages: list[dict[str, Any]],
) -> tuple[str, list[dict[str, Any]]]:
    system_parts: list[str] = []
    converted: list[dict[str, Any]] = []

    def push(role: str, blocks: list[dict[str, Any]]) -> None:
        if not blocks:
            return
        if converted and converted[-1]["role"] == role:
            converted[-1]["content"].extend(blocks)
        else:
            converted.append({"role": role, "content": blocks})

    for message in messages:
        role = message.get("role")
        content = message.get("content")
        if role == "system":
            if content:
                system_parts.append(str(content))
            continue
        if role == "user":
            push("user", [{"type": "text", "text": str(content or "")}])
            continue
        if role == "assistant":
            blocks: list[dict[str, Any]] = []
            if content:
                blocks.append({"type": "text", "text": str(content)})
            for call in message.get("tool_calls") or []:
                function = call.get("function") or {}
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": call.get("id", ""),
                        "name": function.get("name", ""),
                        "input": _loads_arguments(function.get("arguments")),
                    }
                )
            push("assistant", blocks)
            continue
        if role == "tool":
            push(
                "user",
                [
                    {
                        "type": "tool_result",
                        "tool_use_id": message.get("tool_call_id", ""),
                        "content": str(content or ""),
                    }
                ],
            )
    return "\n\n".join(system_parts), converted


class AnthropicChatClient:
    """Native Anthropic Messages API via the official ``anthropic`` SDK."""

    name = "anthropic"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None,
        model: str,
        timeout_s: float = 60.0,
        max_tokens: int = 4096,
        client: Any | None = None,
    ) -> None:
        self.model = model
        self.max_tokens = max_tokens
        if client is not None:
            self._client = client
            return
        from anthropic import Anthropic

        self._client = Anthropic(
            base_url=base_url,
            api_key=api_key or "",
            timeout=timeout_s,
            max_retries=0,
        )

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        started = time.monotonic()
        system, converted = _to_anthropic_messages(messages)
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "messages": converted,
        }
        if system:
            kwargs["system"] = system
        if tools:
            kwargs["tools"] = _to_anthropic_tools(tools)
        try:
            completion = _call_with_retry(lambda: self._client.messages.create(**kwargs))
        except Exception as exc:
            raise _wrap_llm_error("Anthropic request failed", exc) from exc

        text_parts: list[str] = []
        tool_calls: list[dict[str, Any]] = []
        for block in completion.content:
            block_type = getattr(block, "type", None)
            if block_type == "text":
                text_parts.append(getattr(block, "text", ""))
            elif block_type == "tool_use":
                tool_calls.append(
                    {
                        "id": getattr(block, "id", ""),
                        "type": "function",
                        "function": {
                            "name": getattr(block, "name", ""),
                            "arguments": json.dumps(
                                getattr(block, "input", {}), ensure_ascii=False
                            ),
                        },
                    }
                )
        assistant: dict[str, Any] = {
            "role": "assistant",
            "content": "\n".join(text_parts) or None,
        }
        if tool_calls:
            assistant["tool_calls"] = tool_calls
        return LLMResponse(
            message=assistant,
            usage=LLMUsage.from_anthropic(getattr(completion, "usage", None)),
            finish_reason=getattr(completion, "stop_reason", None),
            latency_ms=int((time.monotonic() - started) * 1000),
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
                            "name": "fs_write",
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
    provider = (settings.llm_provider or "auto").lower()
    if provider == "scripted":
        return ScriptedLLM(default_demo_script(), model=settings.llm_model or "scripted-demo")
    resolved: ResolvedConfig = resolve_config(settings)
    if resolved.protocol == "scripted":
        return ScriptedLLM(default_demo_script(), model=resolved.model)
    if resolved.protocol == "openai":
        headers = dict(resolved.headers)
        if resolved.session_header:
            headers["x-opencode-session"] = str(uuid.uuid4())
        return OpenAIChatClient(
            base_url=resolved.base_url or "",
            api_key=resolved.api_key,
            model=resolved.model,
            timeout_s=settings.llm_timeout_s,
            headers=headers,
        )
    if resolved.protocol == "anthropic":
        max_tokens = resolved.model_spec.max_output if resolved.model_spec else None
        return AnthropicChatClient(
            base_url=resolved.base_url or "https://api.anthropic.com",
            api_key=resolved.api_key,
            model=resolved.model,
            timeout_s=settings.llm_timeout_s,
            max_tokens=max_tokens or 4096,
        )
    if resolved.protocol == "azure":
        return AzureOpenAIClient(
            endpoint=resolved.base_url or "",
            api_key=resolved.api_key or "",
            api_version=resolved.api_version or AZURE_API_VERSION_DEFAULT,
            model=resolved.model,
        )
    raise ConfigError(f"unsupported provider protocol: {resolved.protocol}")
