"""Build the configured LLM provider from settings."""

from __future__ import annotations

from job_assistant.config import LLMProviderName, Settings
from job_assistant.errors import ConfigError
from job_assistant.llm.base import LLMProvider
from job_assistant.llm.providers.disabled import DisabledProvider


def build_provider(settings: Settings) -> LLMProvider:
    provider = settings.llm_provider
    model = settings.resolved_llm_model
    if provider == LLMProviderName.NONE:
        return DisabledProvider()
    if model is None:
        raise ConfigError("LLM_MODEL must be set for this provider.")
    if provider == LLMProviderName.ANTHROPIC:
        if settings.anthropic_api_key is None:
            raise ConfigError("LLM_PROVIDER=anthropic but ANTHROPIC_API_KEY is not set.")
        from job_assistant.llm.providers.anthropic_provider import AnthropicProvider

        return AnthropicProvider(
            api_key=settings.anthropic_api_key.get_secret_value(),
            model=model,
            timeout=settings.llm_timeout_seconds,
            refusal_fallback=settings.anthropic_refusal_fallback,
        )
    if provider == LLMProviderName.OPENAI_COMPATIBLE:
        from job_assistant.llm.providers.openai_compatible import OpenAICompatibleProvider

        key = settings.openai_api_key.get_secret_value() if settings.openai_api_key else None
        return OpenAICompatibleProvider(
            base_url=settings.openai_base_url,
            model=model,
            api_key=key,
            timeout=settings.llm_timeout_seconds,
        )
    raise ConfigError(f"Unknown LLM provider: {provider}")  # pragma: no cover
