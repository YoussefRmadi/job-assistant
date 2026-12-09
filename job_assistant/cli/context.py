"""Shared CLI state: settings, database, profile and LLM service (lazily built)."""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property

from rich.console import Console

from job_assistant.config import Settings, load_settings
from job_assistant.database.base import Database
from job_assistant.llm.factory import build_provider
from job_assistant.llm.service import LLMService
from job_assistant.matching.engine import MatchEngine
from job_assistant.matching.weights import load_weights
from job_assistant.models.profile import Profile, load_profile
from job_assistant.utils.http import HttpClient
from job_assistant.utils.logging import configure_logging

console = Console()
err_console = Console(stderr=True)


@dataclass
class AppContext:
    settings: Settings = field(default_factory=load_settings)

    def __post_init__(self) -> None:
        self.settings.ensure_directories()
        configure_logging(
            self.settings.logs_dir, self.settings.log_level, self.settings.console_log_level
        )

    @cached_property
    def db(self) -> Database:
        assert self.settings.database_url is not None
        database = Database(self.settings.database_url)
        database.create_all()
        return database

    @cached_property
    def profile(self) -> Profile:
        assert self.settings.profile_path is not None
        return load_profile(self.settings.profile_path)

    @cached_property
    def llm(self) -> LLMService:
        return LLMService(build_provider(self.settings), max_tokens=self.settings.llm_max_tokens)

    @cached_property
    def engine(self) -> MatchEngine:
        return MatchEngine(load_weights(self.settings.scoring_weights_path))

    def http(self) -> HttpClient:
        return HttpClient(
            timeout=self.settings.http_timeout_seconds, user_agent=self.settings.http_user_agent
        )


_CTX: AppContext | None = None


def get_ctx() -> AppContext:
    global _CTX
    if _CTX is None:
        _CTX = AppContext()
    return _CTX


def reset_ctx() -> None:
    """Forget cached state (used by tests that change environment variables)."""
    global _CTX
    _CTX = None
