"""Application settings loaded from environment variables / ``.env``.

Secrets are stored as :class:`pydantic.SecretStr` so they never appear in reprs or logs.
"""

from __future__ import annotations

import os
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, model_validator

from job_assistant.errors import ConfigError


class LLMProviderName(StrEnum):
    NONE = "none"
    ANTHROPIC = "anthropic"
    OPENAI_COMPATIBLE = "openai_compatible"


DEFAULT_MODELS: dict[LLMProviderName, str] = {
    LLMProviderName.ANTHROPIC: "claude-opus-5",
    LLMProviderName.OPENAI_COMPATIBLE: "gpt-4o-mini",
}

# env var name -> settings field name
_ENV_MAP: dict[str, str] = {
    "JOB_ASSISTANT_DATA_DIR": "data_dir",
    "JOB_ASSISTANT_DATABASE_URL": "database_url",
    "JOB_ASSISTANT_PROFILE_PATH": "profile_path",
    "JOB_ASSISTANT_SCORING_WEIGHTS_PATH": "scoring_weights_path",
    "LLM_PROVIDER": "llm_provider",
    "LLM_MODEL": "llm_model",
    "LLM_TIMEOUT_SECONDS": "llm_timeout_seconds",
    "LLM_MAX_TOKENS": "llm_max_tokens",
    "ANTHROPIC_API_KEY": "anthropic_api_key",
    "ANTHROPIC_REFUSAL_FALLBACK": "anthropic_refusal_fallback",
    "OPENAI_API_KEY": "openai_api_key",
    "OPENAI_BASE_URL": "openai_base_url",
    "BROWSER_HEADLESS": "browser_headless",
    "BROWSER_USE_PERSISTENT_PROFILE": "browser_use_persistent_profile",
    "BROWSER_PROFILE_DIR": "browser_profile_dir",
    "BROWSER_SLOW_MO_MS": "browser_slow_mo_ms",
    "BROWSER_TIMEOUT_MS": "browser_timeout_ms",
    "HTTP_TIMEOUT_SECONDS": "http_timeout_seconds",
    "LOG_LEVEL": "log_level",
    "CONSOLE_LOG_LEVEL": "console_log_level",
}


class Settings(BaseModel):
    """Validated runtime configuration."""

    model_config = ConfigDict(frozen=True)

    data_dir: Path = Path("./data")
    database_url: str | None = None
    profile_path: Path | None = None
    scoring_weights_path: Path | None = None

    llm_provider: LLMProviderName = LLMProviderName.NONE
    llm_model: str | None = None
    llm_timeout_seconds: float = Field(default=120, gt=0)
    llm_max_tokens: int = Field(default=16000, ge=256, le=64000)
    anthropic_api_key: SecretStr | None = None
    anthropic_refusal_fallback: bool = True
    openai_api_key: SecretStr | None = None
    openai_base_url: str = "https://api.openai.com/v1"

    browser_headless: bool = False
    browser_use_persistent_profile: bool = False
    browser_profile_dir: Path | None = None
    browser_slow_mo_ms: int = Field(default=50, ge=0, le=5000)
    browser_timeout_ms: int = Field(default=15000, ge=1000)

    http_timeout_seconds: float = Field(default=20, gt=0)
    http_user_agent: str = "job-assistant/0.1 (personal job search tool)"

    log_level: str = "INFO"
    console_log_level: str = "WARNING"

    @model_validator(mode="after")
    def _fill_derived_paths(self) -> Settings:
        data_dir = self.data_dir
        derived: dict[str, Any] = {}
        if self.database_url is None:
            derived["database_url"] = f"sqlite:///{(data_dir / 'job_assistant.db').as_posix()}"
        if self.profile_path is None:
            derived["profile_path"] = data_dir / "profile.json"
        if self.scoring_weights_path is None:
            derived["scoring_weights_path"] = data_dir / "scoring_weights.json"
        if self.browser_profile_dir is None:
            derived["browser_profile_dir"] = data_dir / "browser_profile"
        for key, value in derived.items():
            object.__setattr__(self, key, value)
        return self

    # --- derived locations -------------------------------------------------
    @property
    def resumes_dir(self) -> Path:
        return self.data_dir / "resumes"

    @property
    def generated_dir(self) -> Path:
        return self.data_dir / "generated"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def resolved_llm_model(self) -> str | None:
        if self.llm_model:
            return self.llm_model
        return DEFAULT_MODELS.get(self.llm_provider)

    def ensure_directories(self) -> None:
        """Create the local data directories (idempotent)."""
        for path in (self.data_dir, self.resumes_dir, self.generated_dir, self.logs_dir):
            path.mkdir(parents=True, exist_ok=True)


def _read_env() -> dict[str, str]:
    values: dict[str, str] = {}
    for env_name, field in _ENV_MAP.items():
        raw = os.environ.get(env_name)
        if raw is not None and raw.strip() != "":
            values[field] = raw.strip()
    return values


def load_settings(env_file: Path | None = None, **overrides: Any) -> Settings:
    """Load settings from ``.env`` (if present) and the process environment.

    Explicit ``overrides`` win over environment values.
    """
    load_dotenv(dotenv_path=env_file, override=False)
    values: dict[str, Any] = _read_env()
    values.update({k: v for k, v in overrides.items() if v is not None})
    try:
        return Settings(**values)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()
        )
        raise ConfigError(f"Invalid configuration: {problems}") from exc


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide cached settings (the CLI entry point may reset this cache)."""
    return load_settings()
