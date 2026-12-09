from __future__ import annotations

import json
from pathlib import Path

import pytest

from job_assistant.errors import ProfileError
from job_assistant.models.enums import EducationLevel
from job_assistant.models.profile import Profile, load_profile
from tests.conftest import ROOT, profile_data


def test_example_profile_is_valid() -> None:
    profile = load_profile(ROOT / "data" / "profile.example.json")
    assert profile.full_name
    assert profile.highest_education == EducationLevel.BACHELOR


def test_empty_profile_is_valid_and_reports_unknowns() -> None:
    profile = Profile()
    missing = profile.missing_fields()
    assert "full_name" in missing
    assert "work_authorization.requires_sponsorship" in missing
    assert profile.first_name is None and profile.last_name is None


def test_unknown_work_authorization_is_not_false() -> None:
    profile = Profile()
    assert profile.work_authorization.is_authorized_in("United States") is None


def test_country_aliases(make_profile) -> None:  # type: ignore[no-untyped-def]
    profile = make_profile()
    assert profile.work_authorization.is_authorized_in("USA") is True
    assert profile.work_authorization.is_authorized_in("U.S.") is True
    assert profile.work_authorization.is_authorized_in("Canada") is None


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({"email": "not-an-email"}, "email"),
        ({"phone": "12"}, "phone"),
        ({"years_of_experience": -1}, "years_of_experience"),
        ({"unexpected_field": 1}, "unexpected_field"),
        ({"preferences": {"minimum_salary": -5}}, "minimum_salary"),
        (
            {
                "work_history": [
                    {"company": "A", "title": "B", "start": "2023-05", "end": "2022-01"}
                ]
            },
            "before start",
        ),
        ({"links": {"linkedin": "not a url"}}, "linkedin"),
    ],
)
def test_invalid_profiles_are_rejected(tmp_path: Path, overrides: dict, fragment: str) -> None:
    path = tmp_path / "profile.json"
    path.write_text(json.dumps(profile_data(**overrides)), encoding="utf-8")
    with pytest.raises(ProfileError) as info:
        load_profile(path)
    assert fragment in str(info.value)


def test_missing_profile_file_has_hint(tmp_path: Path) -> None:
    with pytest.raises(ProfileError) as info:
        load_profile(tmp_path / "nope.json")
    assert info.value.hint and "init" in info.value.hint


def test_skills_deduplicated_case_insensitively(make_profile) -> None:  # type: ignore[no-untyped-def]
    profile = make_profile(skills=["Python", "python ", "SQL"])
    assert profile.skills == ["Python", "SQL"]


def test_name_helpers(make_profile) -> None:  # type: ignore[no-untyped-def]
    profile = make_profile(full_name="Ana Maria Lopez", preferred_first_name="Ana")
    assert profile.first_name == "Ana"
    assert profile.legal_first_name == "Ana"
    assert profile.last_name == "Lopez"
