from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from job_assistant.errors import ConfigError
from job_assistant.matching.engine import MatchEngine
from job_assistant.matching.weights import ScoringWeights, load_weights
from job_assistant.models.enums import (
    EducationLevel,
    EmploymentType,
    JobSource,
    JobStatus,
    RemoteType,
)
from job_assistant.models.job import JobRecord, JobRequirements, Salary
from job_assistant.models.profile import Profile


def job(
    title: str = "Backend Engineer",
    location: str | None = "Chicago, IL",
    description: str = "Fintech payments platform.",
    **req: object,
) -> JobRecord:
    defaults: dict[str, object] = {
        "required_skills": ["python", "sql"],
        "preferred_skills": [],
        "min_years_experience": 2,
        "remote_type": RemoteType.HYBRID,
        "employment_type": EmploymentType.FULL_TIME,
        "salary": Salary(minimum=110000, maximum=140000),
    }
    defaults.update(req)
    return JobRecord(
        id=1,
        title=title,
        company="Acme",
        location=location,
        description=description,
        posting_url=None,
        application_url=None,
        source=JobSource.MANUAL,
        external_id=None,
        status=JobStatus.DISCOVERED,
        discovered_at=datetime(2026, 1, 1),
        requirements=JobRequirements(**defaults),
    )  # type: ignore[arg-type]


@pytest.fixture
def engine() -> MatchEngine:
    return MatchEngine()


def test_strong_match_scores_high_and_explains(engine: MatchEngine, profile: Profile) -> None:
    result = engine.score(profile, job())
    assert result.score >= 90
    assert any("python matches required" in s for s in result.strengths)
    assert any("Location" in s for s in result.strengths)
    assert result.gaps == []
    assert "Fit:" in result.format_text()


def test_missing_required_skill_is_a_gap(engine: MatchEngine, profile: Profile) -> None:
    result = engine.score(profile, job(required_skills=["python", "aws", "kubernetes", "go"]))
    assert any("aws required" in g for g in result.gaps)
    assert result.score < engine.score(profile, job()).score


def test_one_missing_preferred_skill_does_not_reject(engine: MatchEngine, profile: Profile) -> None:
    base = engine.score(profile, job()).score
    with_pref = engine.score(profile, job(preferred_skills=["kubernetes"]))
    assert with_pref.score >= 80
    assert base - with_pref.score <= 10
    assert any("kubernetes preferred" in g for g in with_pref.gaps)


def test_experience_shortfall(engine: MatchEngine, profile: Profile) -> None:
    result = engine.score(profile, job(min_years_experience=6))
    comp = next(c for c in result.components if c.name == "experience")
    assert comp.score is not None and 0.2 <= comp.score < 1
    assert any("6+ years" in g for g in result.gaps)


def test_unknown_profile_experience_is_asked_not_guessed(engine: MatchEngine, make_profile) -> None:  # type: ignore[no-untyped-def]
    result = engine.score(make_profile(years_of_experience=None), job())
    assert any("years_of_experience" in u for u in result.unknowns)


def test_excluded_title_caps_score(engine: MatchEngine, profile: Profile) -> None:
    result = engine.score(profile, job(title="Engineering Manager"))
    assert result.score <= 15
    assert result.caps


def test_avoided_industry_caps_score(engine: MatchEngine, profile: Profile) -> None:
    result = engine.score(profile, job(description="Leading online gambling platform."))
    assert result.score <= 25


def test_remote_job_satisfies_location(engine: MatchEngine, profile: Profile) -> None:
    result = engine.score(profile, job(location="Remote - US", remote_type=RemoteType.REMOTE))
    loc = next(c for c in result.components if c.name == "location")
    assert loc.score == 1.0


def test_location_mismatch_and_onsite(engine: MatchEngine, profile: Profile) -> None:
    result = engine.score(profile, job(location="Austin, TX", remote_type=RemoteType.ONSITE))
    assert any("Austin" in g for g in result.gaps)
    assert any("Onsite role" in g for g in result.gaps)


def test_salary_below_minimum(engine: MatchEngine, profile: Profile) -> None:
    result = engine.score(profile, job(salary=Salary(minimum=60000, maximum=80000)))
    assert any("below your minimum" in g for g in result.gaps)


def test_unknown_job_info_is_neutral_not_zero(engine: MatchEngine, profile: Profile) -> None:
    result = engine.score(
        profile,
        job(salary=None, remote_type=RemoteType.UNKNOWN, employment_type=EmploymentType.UNKNOWN),
    )
    salary = next(c for c in result.components if c.name == "salary")
    assert salary.score == ScoringWeights().unknown_component_score
    assert "Salary not listed" in result.unknowns


def test_education_requirement(engine: MatchEngine, profile: Profile) -> None:
    result = engine.score(profile, job(education_level=EducationLevel.MASTER))
    assert any("master" in g for g in result.gaps)


def test_resume_skills_count(engine: MatchEngine, profile: Profile) -> None:
    j = job(required_skills=["python", "kafka"])
    assert engine.score(profile, j).score < engine.score(profile, j, ["kafka"]).score


def test_weights_are_configurable(tmp_path: Path, profile: Profile) -> None:
    path = tmp_path / "w.json"
    path.write_text(
        json.dumps(
            {
                "components": {
                    "title": 0,
                    "required_skills": 100,
                    "preferred_skills": 0,
                    "experience": 0,
                    "education": 0,
                    "location": 0,
                    "remote": 0,
                    "employment_type": 0,
                    "salary": 0,
                    "industry": 0,
                }
            }
        )
    )
    engine = MatchEngine(load_weights(path))
    assert engine.score(profile, job(title="Chef", required_skills=["python"])).score == 100
    assert engine.score(profile, job(title="Chef", required_skills=["rust"])).score == 0


def test_invalid_weights_rejected(tmp_path: Path) -> None:
    path = tmp_path / "w.json"
    path.write_text(json.dumps({"components": {"title": -1}}))
    with pytest.raises(ConfigError):
        load_weights(path)
    names = (
        "title",
        "required_skills",
        "preferred_skills",
        "experience",
        "education",
        "location",
        "remote",
        "employment_type",
        "salary",
        "industry",
    )
    path.write_text(json.dumps({"components": dict.fromkeys(names, 0)}))
    with pytest.raises(ConfigError):
        load_weights(path)


def test_example_weights_file_is_valid() -> None:
    root = Path(__file__).resolve().parents[1]
    assert load_weights(root / "data" / "scoring_weights.example.json") == ScoringWeights()
