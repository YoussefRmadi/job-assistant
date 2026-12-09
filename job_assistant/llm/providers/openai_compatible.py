"""Provider for any OpenAI-compatible ``/chat/completions`` endpoint.

Works with OpenAI, Azure-style proxies, OpenRouter, Ollama, LM Studio, vLLM, etc.
Uses plain HTTP so no vendor SDK is required.
"""

from __future__ import annotations

import json
from typing import Any

import httpx

from job_assistant.errors import LLMError, LLMRefusalError
from job_assistant.llm.base import LLMProvider, LLMRequest, LLMResponse
from job_assistant.utils.logging import get_logger

log = get_logger(__name__)


class OpenAICompatibleProvider(LLMProvider):
    name = "openai_compatible"

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str | None = None,
        timeout: float = 120.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"), headers=headers, timeout=timeout, transport=transport
        )
        self.model = model

    def complete(self, request: LLMRequest) -> LLMResponse:
        system = request.system
        body: dict[str, Any] = {"model": self.model, "max_tokens": request.max_tokens}
        if request.json_schema is not None:
            system += (
                "\n\nRespond with ONLY a JSON object matching this JSON Schema:\n"
                + json.dumps(request.json_schema)
            )
            body["response_format"] = {"type": "json_object"}
        body["messages"] = [{"role": "system", "content": system}] + [
            {"role": m.role, "content": m.content} for m in request.messages
        ]
        try:
            response = self._client.post("/chat/completions", json=body)
        except httpx.HTTPError as exc:
            raise LLMError(f"Could not reach the LLM endpoint: {type(exc).__name__}") from exc
        if response.status_code in (401, 403):
            raise LLMError(
                "The LLM endpoint rejected the API key.", hint="Check OPENAI_API_KEY in .env."
            )
        if response.status_code == 429:
            raise LLMError("LLM rate limit reached; try again shortly.")
        if response.status_code >= 400:
            raise LLMError(f"LLM endpoint error (HTTP {response.status_code}).")
        try:
            data = response.json()
            choice = data["choices"][0]
            text = choice["message"].get("content") or ""
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError("Unexpected response shape from LLM endpoint.") from exc
        finish = choice.get("finish_reason")
        if finish == "content_filter" or choice["message"].get("refusal"):
            raise LLMRefusalError("The model declined this request.")
        usage = data.get("usage") or {}
        log.info(
            "llm_call",
            provider=self.name,
            model=self.model,
            purpose=request.purpose,
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
        )
        return LLMResponse(
            text=text,
            model=data.get("model", self.model),
            stop_reason=finish,
            usage={
                "input_tokens": usage.get("prompt_tokens", 0),
                "output_tokens": usage.get("completion_tokens", 0),
            },
        )
