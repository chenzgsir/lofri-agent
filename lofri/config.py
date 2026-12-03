"""Application settings (env prefix ``LOFRI_``)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings.

    ``LOFRI_HOME`` overrides the data directory (default ``~/.lofri``).
    """

    model_config = SettingsConfigDict(
        env_prefix="LOFRI_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    home: Path = Field(default_factory=lambda: Path.home() / ".lofri")
    db_name: str = "lofri.db"
    lease_ttl_s: int = 30
    heartbeat_s: int = 5
    worker_heartbeat_s: float = 5.0
    worker_timeout_s: float = 120.0
    context_max_chars: int = 120_000
    max_attempts: int = 3
    superagent_max_parallel: int = 2
    scheduler_max_concurrent: int = 2
    scheduler_interval_s: float = 2.0
    auto_provision: bool = True
    log_level: str = "INFO"

    # Feishu channel (lark-cli owns auth; only the webhook secret lives here).
    feishu_webhook_secret: str | None = None
    feishu_verification_token: str | None = None

    # LLM (OpenAI-compatible or native Anthropic). Key stays in the parent process only.
    llm_provider: str = "auto"  # auto | provider id | custom
    llm_base_url: str | None = None
    llm_api_key: str | None = None
    llm_model: str | None = None
    llm_free_model: str = "hungerg-free"
    llm_prefer_free_for_iteration: bool = True
    llm_timeout_s: float = 60.0
    llm_max_steps: int = 12

    @property
    def db_path(self) -> Path:
        return self.home / self.db_name

    @property
    def workspaces_dir(self) -> Path:
        return self.home / "workspaces"

    @property
    def artifacts_dir(self) -> Path:
        return self.home / "artifacts"

    def ensure_dirs(self) -> None:
        for directory in (self.home, self.workspaces_dir, self.artifacts_dir):
            directory.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached settings for CLI entry points; tests construct ``Settings`` directly."""
    return Settings()
