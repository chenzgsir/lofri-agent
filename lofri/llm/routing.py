"""Model selection for continuous Threads."""

from __future__ import annotations

from lofri.config import Settings
from lofri.errors import LofriError
from lofri.llm.discovery import discover_catalog
from lofri.llm.registry import get_provider, resolve_config


def route_continuous_settings(
    settings: Settings,
    *,
    continuous: bool,
    explicit_model: bool = False,
) -> Settings:
    if (
        not continuous
        or not settings.llm_prefer_free_for_iteration
        or explicit_model
    ):
        return settings
    provider = ""
    try:
        resolved = resolve_config(settings, require_key=False)
        provider = resolved.provider
        if resolved.protocol == "scripted":
            return settings
        catalog, _source = discover_catalog(resolved, settings.home)
        free_models = set(catalog.free_models) - set(catalog.non_tool_models)
    except LofriError:
        try:
            free_models = {
                model.id
                for model in get_provider(provider).models
                if model.free and model.tools
            }
        except LofriError:
            return settings
    if not free_models:
        return settings
    selected = settings.llm_free_model
    if selected not in free_models:
        selected = sorted(free_models)[0]
    return settings.model_copy(update={"llm_model": selected})
