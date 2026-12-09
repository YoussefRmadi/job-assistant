"""LLM layer: grounding, guardrails, REQUIRES_USER_INPUT, providers (all mocked)."""

from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from job_assistant.config import LLMProviderName, Settings
from job_assistant.errors import (
    ConfigError,
    LLMNotConfiguredError,
    LLMRefusalError,
    LLMResponseFormatError,
)
from job_assistant.extraction.pipeline import build_requirements
from job_assistant.llm.base import LLMMessage, LLMRequest
from job_assistant.llm.factory import build_provider
from job_assistant.llm.grounding import Grounding, ungrounded_skills
from job_assistant.llm.prompts import ANTI_HALLUCINATION_RULES, REQUIRES_USER_INPUT, WRITING_PROMPTS
from job_assistant.llm.providers.anthropic_provider import AnthropicProvider
from job_assistant.llm.providers.disabled import DisabledProvider
from job_assistant.llm.providers.openai_compatible import OpenAICompatibleProvider
from job_assistant.llm.service import LLMService
from job_assistant.models.enums import JobSource, JobStatus
from job_assistant.models.job import JobRecord, JobRequirements, RawJobPosting
from job_assistant.models.match import MatchResult
from job_assistant.models.profile import Profile
from tests.conftest import FakeProvider


def _job() -> JobRecord:
    return JobRecord(
        id=7,
        title="Backend Engineer",
        company="Globex",
        location="Remote",
        description="Requirements: Python, Kubernetes.",
        posting_url=None,
        application_url=None,
        source=JobSource.MANUAL,
        external_id=None,
        status=JobStatus.DISCOVERED,
        discovered_at=datetime(2026, 1, 1),
        requirements=JobRequirements(required_skills=["python", "kubernetes"]),
    )


@pytest.fixture
def grounding(profile: Profile) -> Grounding:
    return Grounding(profile, "Software Engineer at Acme Corp. Built Python APIs.", _job())


def test_every_writing_prompt_has_anti_hallucination_rules() -> None:
    assert WRITING_PROMPTS  # fit explanation, cover letter, screening answers
    for name, prompt in WRITING_PROMPTS.items():
        assert ANTI_HALLUCINATION_RULES in prompt, name
        assert REQUIRES_USER_INPUT in prompt, name


def test_writing_calls_send_guardrail_and_grounding(grounding: Grounding) -> None:
    provider = FakeProvider(
        [
            "Dear team, ...",
            {"answer": "Yes", "requires_user_input": False, "reason": "r", "evidence": []},
            "Fits well.",
        ]
    )
    service = LLMService(provider)
    service.draft_cover_letter(grounding)
    service.draft_screening_answer(grounding, "Do you know Python?", ["Yes", "No"])
    service.explain_fit(grounding, MatchResult(score=80, components=[]))
    assert len(provider.requests) == 3
    for request in provider.requests:
        assert ANTI_HALLUCINATION_RULES in request.system
        user = request.messages[0].content
        assert "<profile>" in user and "<resume>" in user and "<job_posting>" in user


def test_cover_letter_sentinel_and_ungrounded_warning(grounding: Grounding) -> None:
    service = LLMService(FakeProvider([REQUIRES_USER_INPUT]))
    assert service.draft_cover_letter(grounding).requires_user_input
    service = LLMService(FakeProvider(["I have years of Kubernetes and Python experience."]))
    draft = service.draft_cover_letter(grounding)
    assert draft.text is not None
    assert any("kubernetes" in w for w in draft.warnings)
    assert not any("python" in w for w in draft.warnings)


def test_screening_answer_requires_user_input(grounding: Grounding) -> None:
    service = LLMService(
        FakeProvider(
            [{"answer": None, "requires_user_input": True, "reason": "unknown", "evidence": []}]
        )
    )
    result = service.draft_screening_answer(grounding, "What is your GPA?")
    assert result.requires_user_input and result.text is None


def test_screening_answer_must_match_options(grounding: Grounding) -> None:
    service = LLMService(
        FakeProvider(
            [{"answer": "Maybe", "requires_user_input": False, "reason": "", "evidence": []}]
        )
    )
    assert service.draft_screening_answer(grounding, "Q?", ["Yes", "No"]).requires_user_input


def test_bad_json_retries_then_fails(grounding: Grounding) -> None:
    provider = FakeProvider(["not json", "still not json"])
    with pytest.raises(LLMResponseFormatError):
        LLMService(provider).draft_screening_answer(grounding, "Q?")
    assert len(provider.requests) == 2


def test_extraction_drops_ungrounded_skills() -> None:
    provider = FakeProvider(
        [
            {
                "required_skills": ["Python", "Rust"],
                "preferred_skills": ["Postgres", "Kafka"],
                "min_years_experience": 4,
                "education_level": "bachelor",
                "industry": "fintech",
            }
        ]
    )
    result = LLMService(provider).extract_requirements(
        "Engineer", "We need Python. Postgres is a plus. 4 years experience."
    )
    assert result.required_skills == ["python"]
    assert result.preferred_skills == ["postgresql"]
    assert set(result.dropped_ungrounded) == {"Rust", "Kafka"}


def test_pipeline_falls_back_to_heuristics_on_llm_failure() -> None:
    raw = RawJobPosting(title="Eng", company="A", description="Requirements:\n- Python\n- SQL")
    req = build_requirements(raw, LLMService(FakeProvider(["garbage", "garbage"])))
    assert req.extraction_method == "heuristic"
    assert req.required_skills == ["python", "sql"]
    assert build_requirements(raw, LLMService(DisabledProvider())).extraction_method == "heuristic"


def test_ungrounded_skills_helper(profile: Profile) -> None:
    g = Grounding(profile, "Worked with Kafka.", None)
    assert ungrounded_skills("Python, Kafka and Terraform", g) == ["terraform"]


def test_disabled_provider_fails_loudly() -> None:
    with pytest.raises(LLMNotConfiguredError):
        DisabledProvider().complete(LLMRequest(system="s", messages=[], purpose="x"))


def test_factory_requires_keys() -> None:
    assert isinstance(build_provider(Settings()), DisabledProvider)
    with pytest.raises(ConfigError):
        build_provider(Settings(llm_provider=LLMProviderName.ANTHROPIC))


def test_settings_hide_secrets() -> None:
    settings = Settings(
        llm_provider=LLMProviderName.ANTHROPIC, anthropic_api_key="sk-ant-secret-value-123"
    )  # type: ignore[arg-type]
    assert "sk-ant-secret" not in repr(settings)
    assert settings.resolved_llm_model == "claude-opus-5"


# --- providers with mocked transports ------------------------------------------------
class _FakeMessages:
    def __init__(self, response: Any) -> None:
        self.response = response
        self.kwargs: dict[str, Any] = {}

    def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        return self.response


def _anthropic_response(text: str, stop: str = "end_turn") -> Any:
    return SimpleNamespace(
        content=[
            SimpleNamespace(type="thinking", thinking=""),
            SimpleNamespace(type="text", text=text),
        ],
        model="claude-opus-5",
        stop_reason=stop,
        usage=SimpleNamespace(input_tokens=10, output_tokens=5),
    )


def test_anthropic_provider_request_shape() -> None:
    messages = _FakeMessages(_anthropic_response('{"ok": true}'))
    client = SimpleNamespace(messages=messages, beta=SimpleNamespace(messages=messages))
    provider = AnthropicProvider(api_key="k", model="claude-opus-5", client=client)
    schema = {"type": "object", "properties": {}, "additionalProperties": False}
    response = provider.complete(
        LLMRequest(system="sys", messages=[LLMMessage("user", "hi")], json_schema=schema)
    )
    assert response.text == '{"ok": true}'
    assert messages.kwargs["output_config"]["format"]["schema"] == schema
    assert messages.kwargs["system"] == "sys"
    assert messages.kwargs["fallbacks"] == "default"


def test_anthropic_refusal_raises() -> None:
    messages = _FakeMessages(_anthropic_response("", stop="refusal"))
    client = SimpleNamespace(messages=messages, beta=SimpleNamespace(messages=messages))
    provider = AnthropicProvider(api_key="k", model="claude-sonnet-5", client=client)
    with pytest.raises(LLMRefusalError):
        provider.complete(LLMRequest(system="s", messages=[LLMMessage("user", "x")]))
    assert "fallbacks" not in messages.kwargs  # only on models that support it


def test_openai_compatible_provider() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "model": "m",
                "choices": [{"message": {"content": "hello"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 3, "completion_tokens": 1},
            },
        )

    provider = OpenAICompatibleProvider(
        base_url="http://llm.local/v1",
        model="m",
        api_key="secret",
        transport=httpx.MockTransport(handler),
    )
    out = provider.complete(
        LLMRequest(
            system="sys", messages=[LLMMessage("user", "hi")], json_schema={"type": "object"}
        )
    )
    assert out.text == "hello"
    assert seen["auth"] == "Bearer secret"
    assert seen["body"]["messages"][0]["role"] == "system"
    assert seen["body"]["response_format"] == {"type": "json_object"}
