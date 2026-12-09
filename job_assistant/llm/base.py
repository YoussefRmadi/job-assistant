"""Provider-agnostic LLM interface.

Application code depends only on :class:`LLMProvider`; concrete providers live in
:mod:`job_assistant.llm.providers` and are selected by :func:`build_provider`.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass(frozen=True)
class LLMMessage:
    role: Literal["user", "assistant"]
    content: str


@dataclass(frozen=True)
class LLMRequest:
    system: str
    messages: list[LLMMessage]
    max_tokens: int = 4096
    # When set, the provider should constrain output to JSON matching this schema
    # (natively if supported, otherwise via instructions). Callers always re-validate.
    json_schema: dict[str, Any] | None = None
    purpose: str = "general"  # for logging only


@dataclass(frozen=True)
class LLMResponse:
    text: str
    model: str
    stop_reason: str | None = None
    usage: dict[str, int] = field(default_factory=dict)


class LLMProvider(ABC):
    name: str
    model: str

    @abstractmethod
    def complete(self, request: LLMRequest) -> LLMResponse:
        """Run one completion. Raise :class:`~job_assistant.errors.LLMError` subclasses."""

    @property
    def available(self) -> bool:
        return True
