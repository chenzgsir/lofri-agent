"""LLM package."""

from lofri.llm.client import (
    AnthropicChatClient,
    AzureOpenAIClient,
    LLMClient,
    LLMError,
    LLMResponse,
    LLMUsage,
    OpenAIChatClient,
    ScriptedLLM,
    build_llm,
    default_demo_script,
)
from lofri.llm.credentials import read_dsh_refs, resolve_dsh_key
from lofri.llm.discovery import fetch_models, load_cached, save_cache
from lofri.llm.registry import (
    PROVIDERS,
    ModelSpec,
    ProviderSpec,
    ResolvedConfig,
    find_model,
    get_provider,
    provider_ids,
    resolve_config,
    save_preference,
)

__all__ = [
    "AnthropicChatClient",
    "AzureOpenAIClient",
    "LLMClient",
    "LLMError",
    "LLMResponse",
    "LLMUsage",
    "ModelSpec",
    "OpenAIChatClient",
    "PROVIDERS",
    "ProviderSpec",
    "ResolvedConfig",
    "ScriptedLLM",
    "build_llm",
    "default_demo_script",
    "fetch_models",
    "find_model",
    "get_provider",
    "load_cached",
    "provider_ids",
    "read_dsh_refs",
    "resolve_config",
    "resolve_dsh_key",
    "save_cache",
    "save_preference",
]
