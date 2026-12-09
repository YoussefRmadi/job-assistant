"""Provider used when LLM_PROVIDER=none: fails loudly instead of pretending to work."""

from __future__ import annotations

from job_assistant.errors import LLMNotConfiguredError
from job_assistant.llm.base import LLMProvider, LLMRequest, LLMResponse


class DisabledProvider(LLMProvider):
    name = "none"
    model = "none"

    def complete(self, request: LLMRequest) -> LLMResponse:
        raise LLMNotConfiguredError(
            f"LLM feature '{request.purpose}' requested but LLM_PROVIDER is 'none'."
        )

    @property
    def available(self) -> bool:
        return False
