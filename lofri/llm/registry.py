"""Provider and model registry.

Design follows what mature agents do (Cline / Continue / OpenHands / LiteLLM):
a small vendor registry, protocol families (OpenAI-compatible / Anthropic /
Azure), environment-variable conventions, and dynamic model discovery instead of
hard-coding every model forever.

The built-in model lists are **convenience seeds**; any ``model`` id is accepted
by the client, and ``lofri llm models --refresh`` asks the vendor for its live
list (cached under ``LOFRI_HOME``).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from lofri.config import Settings
from lofri.errors import ConfigError


@dataclass(frozen=True)
class ModelSpec:
    id: str
    context_window: int | None = None
    max_output: int | None = None
    tools: bool = True
    vision: bool = False
    note: str = ""
    input_usd_per_mtok: float | None = None
    output_usd_per_mtok: float | None = None
    free: bool = False


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    label: str
    protocol: str  # openai | anthropic | azure
    base_url: str | None
    default_model: str
    api_key_envs: tuple[str, ...] = ()
    docs_url: str = ""
    models: tuple[ModelSpec, ...] = ()
    headers: tuple[tuple[str, str], ...] = ()
    requires_api_key: bool = True
    requires_session_header: bool = False
    dsh_credentials: bool = False
    note: str = ""


def _m(
    model_id: str,
    *,
    ctx: int | None = None,
    out: int | None = None,
    tools: bool = True,
    vision: bool = False,
    note: str = "",
    in_usd: float | None = None,
    out_usd: float | None = None,
    free: bool = False,
) -> ModelSpec:
    return ModelSpec(
        id=model_id,
        context_window=ctx,
        max_output=out,
        tools=tools,
        vision=vision,
        note=note,
        input_usd_per_mtok=in_usd,
        output_usd_per_mtok=out_usd,
        free=free,
    )


PROVIDERS: dict[str, ProviderSpec] = {
    "openai": ProviderSpec(
        id="openai",
        label="OpenAI",
        protocol="openai",
        base_url="https://api.openai.com/v1",
        default_model="gpt-4.1-mini",
        api_key_envs=("OPENAI_API_KEY",),
        docs_url="https://platform.openai.com/docs/models",
        models=(
            _m("gpt-4.1", ctx=1_047_576, out=32_768),
            _m("gpt-4.1-mini", ctx=1_047_576, out=32_768),
            _m("gpt-4o", ctx=128_000, out=16_384, vision=True),
            _m("gpt-4o-mini", ctx=128_000, out=16_384, vision=True),
            _m("o3", ctx=200_000, out=100_000),
            _m("o4-mini", ctx=200_000, out=100_000),
        ),
    ),
    "anthropic": ProviderSpec(
        id="anthropic",
        label="Anthropic",
        protocol="anthropic",
        base_url="https://api.anthropic.com",
        default_model="claude-sonnet-4-20250514",
        api_key_envs=("ANTHROPIC_API_KEY",),
        docs_url="https://docs.anthropic.com/en/docs/about-claude/models",
        models=(
            _m("claude-sonnet-4-20250514", ctx=200_000, out=64_000, vision=True),
            _m("claude-opus-4-20250514", ctx=200_000, out=32_000, vision=True),
            _m("claude-3-5-sonnet-20241022", ctx=200_000, out=8_192, vision=True),
            _m("claude-3-5-haiku-20241022", ctx=200_000, out=8_192, vision=True),
        ),
        note="native Messages API (official anthropic SDK)",
    ),
    "deepseek": ProviderSpec(
        id="deepseek",
        label="DeepSeek",
        protocol="openai",
        base_url="https://api.deepseek.com/v1",
        default_model="deepseek-chat",
        api_key_envs=("DEEPSEEK_API_KEY",),
        docs_url="https://api-docs.deepseek.com/",
        models=(
            _m("deepseek-chat", ctx=128_000, out=8_192),
            _m("deepseek-reasoner", ctx=128_000, out=32_768),
        ),
    ),
    "google": ProviderSpec(
        id="google",
        label="Google Gemini",
        protocol="openai",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        default_model="gemini-2.5-flash",
        api_key_envs=("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        docs_url="https://ai.google.dev/gemini-api/docs/openai",
        models=(
            _m("gemini-2.5-pro", ctx=1_048_576, out=65_536, vision=True),
            _m("gemini-2.5-flash", ctx=1_048_576, out=65_536, vision=True),
            _m("gemini-2.0-flash", ctx=1_048_576, out=8_192, vision=True),
        ),
        note="Gemini OpenAI-compatible endpoint",
    ),
    "groq": ProviderSpec(
        id="groq",
        label="Groq",
        protocol="openai",
        base_url="https://api.groq.com/openai/v1",
        default_model="llama-3.3-70b-versatile",
        api_key_envs=("GROQ_API_KEY",),
        docs_url="https://console.groq.com/docs/models",
        models=(
            _m("llama-3.3-70b-versatile", ctx=128_000, out=32_768),
            _m("llama-3.1-8b-instant", ctx=128_000, out=8_192),
        ),
    ),
    "mistral": ProviderSpec(
        id="mistral",
        label="Mistral AI",
        protocol="openai",
        base_url="https://api.mistral.ai/v1",
        default_model="mistral-large-latest",
        api_key_envs=("MISTRAL_API_KEY",),
        docs_url="https://docs.mistral.ai/getting-started/models/",
        models=(
            _m("mistral-large-latest", ctx=128_000, out=8_192),
            _m("mistral-small-latest", ctx=128_000, out=8_192),
            _m("codestral-latest", ctx=256_000, out=8_192),
        ),
    ),
    "xai": ProviderSpec(
        id="xai",
        label="xAI Grok",
        protocol="openai",
        base_url="https://api.x.ai/v1",
        default_model="grok-3",
        api_key_envs=("XAI_API_KEY",),
        docs_url="https://docs.x.ai/docs/models",
        models=(
            _m("grok-3", ctx=131_072, out=8_192),
            _m("grok-3-mini", ctx=131_072, out=8_192),
        ),
    ),
    "moonshot": ProviderSpec(
        id="moonshot",
        label="Moonshot / Kimi",
        protocol="openai",
        base_url="https://api.moonshot.cn/v1",
        default_model="moonshot-v1-32k",
        api_key_envs=("MOONSHOT_API_KEY",),
        docs_url="https://platform.moonshot.cn/docs",
        models=(
            _m("moonshot-v1-8k", ctx=8_192, out=4_096),
            _m("moonshot-v1-32k", ctx=32_768, out=4_096),
            _m("moonshot-v1-128k", ctx=131_072, out=4_096),
        ),
    ),
    "qwen": ProviderSpec(
        id="qwen",
        label="Alibaba Qwen (DashScope)",
        protocol="openai",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        default_model="qwen-plus",
        api_key_envs=("DASHSCOPE_API_KEY", "QWEN_API_KEY"),
        docs_url="https://help.aliyun.com/zh/model-studio/",
        models=(
            _m("qwen-max", ctx=32_768, out=8_192),
            _m("qwen-plus", ctx=131_072, out=8_192),
            _m("qwen-turbo", ctx=1_000_000, out=8_192),
        ),
    ),
    "zhipu": ProviderSpec(
        id="zhipu",
        label="Zhipu GLM",
        protocol="openai",
        base_url="https://open.bigmodel.cn/api/paas/v4",
        default_model="glm-4-plus",
        api_key_envs=("ZHIPUAI_API_KEY",),
        docs_url="https://open.bigmodel.cn/dev/api",
        models=(
            _m("glm-4-plus", ctx=128_000, out=4_096),
            _m("glm-4-air", ctx=128_000, out=4_096),
            _m("glm-4-flash", ctx=128_000, out=4_096),
        ),
    ),
    "siliconflow": ProviderSpec(
        id="siliconflow",
        label="SiliconFlow",
        protocol="openai",
        base_url="https://api.siliconflow.cn/v1",
        default_model="deepseek-ai/DeepSeek-V3",
        api_key_envs=("SILICONFLOW_API_KEY",),
        docs_url="https://docs.siliconflow.cn/",
        models=(
            _m("deepseek-ai/DeepSeek-V3", ctx=128_000, out=8_192),
            _m("Qwen/Qwen2.5-72B-Instruct", ctx=32_768, out=8_192),
            _m("Pro/Llama-3.3-70B-Instruct", ctx=128_000, out=8_192),
        ),
    ),
    "openrouter": ProviderSpec(
        id="openrouter",
        label="OpenRouter",
        protocol="openai",
        base_url="https://openrouter.ai/api/v1",
        default_model="deepseek/deepseek-chat",
        api_key_envs=("OPENROUTER_API_KEY",),
        docs_url="https://openrouter.ai/models",
        models=(
            _m("deepseek/deepseek-chat"),
            _m("openai/gpt-4o"),
            _m("anthropic/claude-sonnet-4"),
            _m("google/gemini-2.5-pro"),
        ),
        headers=(("X-Title", "Lofri"),),
        note="300+ models behind one key; model ids use vendor/model",
    ),
    "opencode-go": ProviderSpec(
        id="opencode-go",
        label="OpenCode Go",
        protocol="openai",
        base_url="https://opencode.ai/inference/go/v1",
        default_model="deepseek-v4.1-flash",
        api_key_envs=("OPENCODE_GO_API_KEY", "OPENCODE_API_KEY"),
        docs_url="https://opencode.ai/go",
        models=(
            _m("deepseek-v4.1-flash", ctx=1_000_000, out=384_000, vision=True),
            _m("deepseek-v4-pro", ctx=1_000_000, out=384_000),
            _m("deepseek-v4-flash", ctx=1_000_000, out=384_000),
            _m("qwen3.8-flash", ctx=1_000_000, out=131_072, vision=True),
            _m("glm-5.3", ctx=1_000_000, out=131_072),
            _m(
                "hungerg-free",
                in_usd=0.0,
                out_usd=0.0,
                free=True,
                note="OpenCode Go zero-price model for continuous tasks",
            ),
        ),
        requires_session_header=True,
        dsh_credentials=True,
        note="OpenCode Go gateway; requires x-opencode-session (added per client)",
    ),
    "together": ProviderSpec(
        id="together",
        label="Together AI",
        protocol="openai",
        base_url="https://api.together.xyz/v1",
        default_model="meta-llama/Llama-3.3-70B-Instruct-Turbo",
        api_key_envs=("TOGETHER_API_KEY",),
        docs_url="https://docs.together.ai/docs/models",
        models=(
            _m("meta-llama/Llama-3.3-70B-Instruct-Turbo", ctx=131_072, out=4_096),
            _m("Qwen/Qwen2.5-72B-Instruct-Turbo", ctx=32_768, out=4_096),
        ),
    ),
    "fireworks": ProviderSpec(
        id="fireworks",
        label="Fireworks AI",
        protocol="openai",
        base_url="https://api.fireworks.ai/inference/v1",
        default_model="accounts/fireworks/models/llama-v3p3-70b-instruct",
        api_key_envs=("FIREWORKS_API_KEY",),
        docs_url="https://docs.fireworks.ai/models",
        models=(
            _m("accounts/fireworks/models/llama-v3p3-70b-instruct", ctx=131_072, out=8_192),
            _m("accounts/fireworks/models/qwen2p5-72b-instruct", ctx=32_768, out=8_192),
        ),
    ),
    "ollama": ProviderSpec(
        id="ollama",
        label="Ollama (local)",
        protocol="openai",
        base_url="http://127.0.0.1:11434/v1",
        default_model="qwen2.5:14b",
        requires_api_key=False,
        docs_url="https://ollama.com/library",
        models=(
            _m("qwen2.5:14b", ctx=32_768, out=8_192),
            _m("qwen2.5-coder:7b", ctx=32_768, out=8_192),
            _m("llama3.1:8b", ctx=131_072, out=8_192),
            _m("deepseek-r1:14b", ctx=32_768, out=8_192),
        ),
    ),
    "vllm": ProviderSpec(
        id="vllm",
        label="vLLM (self-hosted)",
        protocol="openai",
        base_url="http://127.0.0.1:8000/v1",
        default_model="your-served-model",
        requires_api_key=False,
        docs_url="https://docs.vllm.ai/en/latest/serving/openai_compatible_server.html",
        models=(),
        note="model id must be the --served-model-name of your vLLM server",
    ),
    "lmstudio": ProviderSpec(
        id="lmstudio",
        label="LM Studio (local)",
        protocol="openai",
        base_url="http://127.0.0.1:1234/v1",
        default_model="local-model",
        requires_api_key=False,
        docs_url="https://lmstudio.ai/docs/api",
        models=(),
    ),
    "azure": ProviderSpec(
        id="azure",
        label="Azure OpenAI",
        protocol="azure",
        base_url=None,
        default_model="your-deployment",
        api_key_envs=("AZURE_OPENAI_API_KEY",),
        docs_url="https://learn.microsoft.com/azure/ai-services/openai/",
        models=(),
        note="set AZURE_OPENAI_ENDPOINT; model = deployment name",
    ),
}

PROVIDER_ALIASES: dict[str, str] = {
    "gemini": "google",
    "claude": "anthropic",
    "kimi": "moonshot",
    "dashscope": "qwen",
    "glm": "zhipu",
    "grok": "xai",
    "azure-openai": "azure",
    "azure_openai": "azure",
    "local": "ollama",
    "opencode": "opencode-go",
    "opencode_go": "opencode-go",
}

AZURE_API_VERSION_DEFAULT = "2024-10-21"


def provider_ids() -> list[str]:
    return sorted(PROVIDERS)


def get_provider(provider: str) -> ProviderSpec:
    key = PROVIDER_ALIASES.get(provider, provider)
    spec = PROVIDERS.get(key)
    if spec is None:
        known = ", ".join(provider_ids())
        raise ConfigError(f"unknown provider {provider!r}; known: {known}, or use 'custom'")
    return spec


def find_model(provider: str, model: str) -> ModelSpec | None:
    spec = PROVIDERS.get(provider)
    if spec is None:
        return None
    for item in spec.models:
        if item.id == model:
            return item
    return None


@dataclass(frozen=True)
class ResolvedConfig:
    provider: str
    label: str
    protocol: str
    model: str
    base_url: str | None
    api_key: str | None
    headers: tuple[tuple[str, str], ...] = ()
    model_spec: ModelSpec | None = None
    source: str = "provider-default"
    api_version: str | None = None
    session_header: bool = False
    key_source: str = "none"

    @property
    def masked_key(self) -> str:
        if not self.api_key:
            return "unset"
        return self.api_key[:4] + "…" + self.api_key[-2:] if len(self.api_key) > 8 else "set"


def preference_path(home: Path) -> Path:
    return home / "llm.json"


def load_preference(home: Path) -> dict[str, str] | None:
    path = preference_path(home)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def save_preference(
    home: Path, *, provider: str, model: str | None = None, base_url: str | None = None
) -> Path:
    home.mkdir(parents=True, exist_ok=True)
    path = preference_path(home)
    data: dict[str, str] = {"provider": provider}
    if model:
        data["model"] = model
    if base_url:
        data["base_url"] = base_url
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def clear_preference(home: Path) -> None:
    path = preference_path(home)
    if path.exists():
        path.unlink()


def pricing_path(home: Path) -> Path:
    return home / "pricing.json"


def load_pricing(home: Path) -> dict[str, dict[str, float]]:
    """User-supplied prices keyed by model id: ``{"<model>": {"input": x, "output": y}}``.

    Gateway/alias model ids are not in any vendor list, so the operator owns the
    numbers rather than the registry guessing them.
    """
    path = pricing_path(home)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    prices: dict[str, dict[str, float]] = {}
    for model, entry in data.items():
        if not isinstance(entry, dict):
            continue
        try:
            prices[str(model)] = {
                "input": float(entry["input"]),
                "output": float(entry["output"]),
            }
        except (KeyError, TypeError, ValueError):
            continue
    return prices


def save_price(
    home: Path, model: str, *, input_usd_per_mtok: float, output_usd_per_mtok: float
) -> Path:
    home.mkdir(parents=True, exist_ok=True)
    prices = load_pricing(home)
    prices[model] = {"input": input_usd_per_mtok, "output": output_usd_per_mtok}
    path = pricing_path(home)
    path.write_text(json.dumps(prices, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def model_price(model: str, home: Path) -> tuple[float, float] | None:
    """USD per 1M tokens as ``(input, output)``, or None when unpriced."""
    override = load_pricing(home).get(model)
    if override is not None:
        return override["input"], override["output"]
    for provider in PROVIDERS.values():
        for spec in provider.models:
            if (
                spec.id == model
                and spec.input_usd_per_mtok is not None
                and spec.output_usd_per_mtok is not None
            ):
                return spec.input_usd_per_mtok, spec.output_usd_per_mtok
    return None


def usage_usd(
    model: str, home: Path, *, prompt_tokens: int, completion_tokens: int
) -> float | None:
    """Cost of one call, or None when the model has no known price."""
    price = model_price(model, home)
    if price is None:
        return None
    return (prompt_tokens * price[0] + completion_tokens * price[1]) / 1_000_000


def _first_env(names: tuple[str, ...]) -> str | None:
    for name in names:
        value = os.environ.get(name)
        if value:
            return value
    return None


def resolve_config(settings: Settings, *, require_key: bool = True) -> ResolvedConfig:
    """Resolve provider/model/base_url/key from env + preference file + registry defaults."""
    preference = load_preference(settings.home) or {}

    provider_id = settings.llm_provider
    source = "env"
    if provider_id in {"", "auto", None}:
        provider_id = str(preference.get("provider") or "")
        source = "preference" if provider_id else "env"

    if not provider_id:
        if settings.llm_base_url:
            provider_id = "custom"
        else:
            raise ConfigError(
                "no LLM selected: run `lofri llm use <provider>` or set "
                "LOFRI_LLM_PROVIDER / LOFRI_LLM_BASE_URL"
            )

    provider_id = PROVIDER_ALIASES.get(provider_id, provider_id)
    if provider_id == "scripted":
        preference_provider = str(preference.get("provider") or "")
        scripted_model = settings.llm_model
        if not scripted_model and preference_provider == "scripted":
            scripted_model = str(preference.get("model") or "")
        return ResolvedConfig(
            provider="scripted",
            label="Scripted (offline demo)",
            protocol="scripted",
            model=scripted_model or "scripted-demo",
            base_url=None,
            api_key=None,
            source=source,
            key_source="none",
        )
    if provider_id == "custom":
        custom_model = settings.llm_model or str(preference.get("model") or "custom-model")
        custom_base_url = settings.llm_base_url or str(preference.get("base_url") or "")
        if not custom_base_url:
            raise ConfigError("provider 'custom' requires LOFRI_LLM_BASE_URL")
        custom_api_key = settings.llm_api_key or _first_env(("LOFRI_LLM_API_KEY",))
        return ResolvedConfig(
            provider="custom",
            label="Custom OpenAI-compatible",
            protocol="openai",
            model=custom_model,
            base_url=custom_base_url,
            api_key=custom_api_key,
            source="custom",
            key_source="env" if custom_api_key else "none",
        )

    spec = get_provider(provider_id)
    model = settings.llm_model or str(preference.get("model") or "") or spec.default_model
    base_url: str | None = (
        settings.llm_base_url or str(preference.get("base_url") or "") or spec.base_url
    )
    api_key = settings.llm_api_key or _first_env(spec.api_key_envs)
    key_source = "env" if api_key else "none"
    if api_key is None and spec.dsh_credentials:
        from lofri.llm.credentials import resolve_dsh_key

        api_key = resolve_dsh_key(spec.api_key_envs)
        if api_key:
            key_source = "dsh"
    if spec.requires_api_key and not api_key and require_key:
        envs = " / ".join(spec.api_key_envs) or "LOFRI_LLM_API_KEY"
        raise ConfigError(
            f"{spec.label} requires an API key; set {envs} or LOFRI_LLM_API_KEY"
        )
    if spec.protocol == "azure":
        base_url = base_url or os.environ.get("AZURE_OPENAI_ENDPOINT")
        if not base_url:
            raise ConfigError("Azure OpenAI requires AZURE_OPENAI_ENDPOINT")
    api_version = None
    if spec.protocol == "azure":
        api_version = os.environ.get("AZURE_OPENAI_API_VERSION", AZURE_API_VERSION_DEFAULT)
    headers = list(spec.headers)
    referer = os.environ.get("LOFRI_HTTP_REFERER")
    if referer and spec.id == "openrouter":
        headers.append(("HTTP-Referer", referer))
    if settings.llm_model or settings.llm_provider not in {"", "auto"}:
        source = "env"
    elif preference:
        source = "preference"
    return ResolvedConfig(
        provider=spec.id,
        label=spec.label,
        protocol=spec.protocol,
        model=model,
        base_url=base_url,
        api_key=api_key,
        headers=tuple(headers),
        model_spec=find_model(spec.id, model),
        source=source,
        api_version=api_version,
        session_header=spec.requires_session_header,
        key_source=key_source,
    )
