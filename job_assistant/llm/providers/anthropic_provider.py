"""Anthropic Claude provider (official ``anthropic`` SDK; install with ``--extra anthropic``)."""

from __future__ import annotations

from typing import Any

from job_assistant.errors import LLMError, LLMNotConfiguredError, LLMRefusalError
from job_assistant.llm.base import LLMProvider, LLMRequest, LLMResponse
from job_assistant.utils.logging import get_logger

log = get_logger(__name__)

# Models that support the server-side refusal fallback (`fallbacks: "default"`).
_FALLBACK_MODELS = {"claude-opus-5", "claude-fable-5-1"}
_FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicProvider(LLMProvider):
    name = "anthropic"

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        timeout: float = 120.0,
        refusal_fallback: bool = True,
        client: Any | None = None,
    ) -> None:
        if client is None:
            try:
                import anthropic
            except ImportError as exc:  # pragma: no cover - depends on install extras
                raise LLMNotConfiguredError(
                    "The 'anthropic' package is not installed.",
                    hint="Run `uv sync --extra anthropic`.",
                ) from exc
            client = anthropic.Anthropic(api_key=api_key, timeout=timeout, max_retries=2)
        self._client = client
        self.model = model
        self._refusal_fallback = refusal_fallback and model in _FALLBACK_MODELS

    def complete(self, request: LLMRequest) -> LLMResponse:
        import anthropic

        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": request.max_tokens,
            "system": request.system,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
        }
        if request.json_schema is not None:
            kwargs["output_config"] = {
                "format": {"type": "json_schema", "schema": request.json_schema}
            }
        try:
            if self._refusal_fallback:
                response = self._client.beta.messages.create(
                    **kwargs, betas=[_FALLBACK_BETA], fallbacks="default"
                )
            else:
                response = self._client.messages.create(**kwargs)
        except anthropic.AuthenticationError as exc:
            raise LLMError(
                "Anthropic rejected the API key.", hint="Check ANTHROPIC_API_KEY in .env."
            ) from exc
        except anthropic.NotFoundError as exc:
            raise LLMError(
                f"Anthropic model '{self.model}' not found.", hint="Check LLM_MODEL in .env."
            ) from exc
        except anthropic.RateLimitError as exc:
            raise LLMError("Anthropic rate limit reached; try again shortly.") from exc
        except anthropic.BadRequestError as exc:
            raise LLMError(f"Anthropic rejected the request: {exc.message}") from exc
        except anthropic.APIStatusError as exc:
            raise LLMError(f"Anthropic API error (HTTP {exc.status_code}).") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError("Could not reach the Anthropic API (network error).") from exc

        if response.stop_reason == "refusal":
            raise LLMRefusalError("The model declined this request.")
        text = "".join(block.text for block in response.content if block.type == "text")
        if response.stop_reason == "max_tokens":
            log.warning("llm_output_truncated", purpose=request.purpose)
            if request.json_schema is not None:
                raise LLMError(
                    "Model output was truncated (max_tokens).", hint="Increase LLM_MAX_TOKENS."
                )
        usage = {
            "input_tokens": getattr(response.usage, "input_tokens", 0) or 0,
            "output_tokens": getattr(response.usage, "output_tokens", 0) or 0,
        }
        log.info(
            "llm_call", provider=self.name, model=response.model, purpose=request.purpose, **usage
        )
        return LLMResponse(
            text=text, model=response.model, stop_reason=response.stop_reason, usage=usage
        )
