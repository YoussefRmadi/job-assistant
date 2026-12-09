"""Shared fixtures. No test touches the network or a real LLM."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from job_assistant.database.base import Database
from job_assistant.llm.base import LLMProvider, LLMRequest, LLMResponse
from job_assistant.models.profile import Profile

FIXTURES = Path(__file__).parent / "fixtures"
ROOT = Path(__file__).resolve().parents[1]


def profile_data(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "full_name": "Test Person",
        "email": "test.person@example.com",
        "phone": "+1 555 010 0000",
        "location": {"city": "Chicago", "state": "IL", "country": "United States"},
        "links": {
            "linkedin": "https://www.linkedin.com/in/test-person",
            "github": "https://github.com/test-person",
        },
        "years_of_experience": 3,
        "skills": ["Python", "SQL", "PostgreSQL", "Docker"],
        "education": [
            {
                "institution": "Test University",
                "degree": "B.S. Computer Science",
                "level": "bachelor",
                "field_of_study": "Computer Science",
            }
        ],
        "work_history": [
            {
                "company": "Acme Corp",
                "title": "Software Engineer",
                "start": "2022-06",
                "current": True,
                "technologies": ["FastAPI"],
            }
        ],
        "work_authorization": {
            "authorized_countries": ["United States"],
            "requires_sponsorship": False,
        },
        "preferences": {
            "desired_titles": ["Backend Engineer", "Software Engineer"],
            "excluded_titles": ["Manager"],
            "desired_locations": ["Chicago, IL"],
            "remote_preferences": ["remote", "hybrid"],
            "minimum_salary": 100000,
            "employment_types": ["full_time"],
            "industries_of_interest": ["fintech"],
            "industries_to_avoid": ["gambling"],
            "willing_to_relocate": False,
        },
    }
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(data.get(key), dict):
            data[key] = {**data[key], **value}
        else:
            data[key] = value
    return data


@pytest.fixture
def make_profile() -> Callable[..., Profile]:
    def _make(**overrides: Any) -> Profile:
        return Profile.model_validate(profile_data(**overrides))

    return _make


@pytest.fixture
def profile(make_profile: Callable[..., Profile]) -> Profile:
    return make_profile()


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Database]:
    database = Database(f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    database.create_all()
    yield database
    database.engine.dispose()


class FakeProvider(LLMProvider):
    """Deterministic LLM stand-in: returns queued responses and records requests."""

    name = "fake"
    model = "fake-model"

    def __init__(
        self,
        responses: list[str | dict[str, Any]] | None = None,
        default: str | dict[str, Any] = "REQUIRES_USER_INPUT",
    ) -> None:
        self.responses = list(responses or [])
        self.default = default
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        item = self.responses.pop(0) if self.responses else self.default
        text = json.dumps(item) if isinstance(item, dict) else item
        return LLMResponse(text=text, model=self.model)


@pytest.fixture
def fake_provider() -> FakeProvider:
    return FakeProvider()
