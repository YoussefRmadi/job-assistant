"""User profile schema.

Every field is optional: *missing means unknown*. Nothing downstream may invent a value
for a missing field — it must be reported via :meth:`Profile.missing_fields` and asked for.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    HttpUrl,
    ValidationError,
    field_validator,
    model_validator,
)

from job_assistant.errors import ProfileError
from job_assistant.models.enums import EducationLevel, EmploymentType, RemoteType

YearMonth = Annotated[str, Field(pattern=r"^\d{4}(-(0[1-9]|1[0-2]))?$")]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Location(_Strict):
    city: str | None = None
    state: str | None = None
    country: str | None = None

    def display(self) -> str | None:
        parts = [p for p in (self.city, self.state, self.country) if p]
        return ", ".join(parts) if parts else None


class Education(_Strict):
    institution: str
    degree: str | None = None
    level: EducationLevel | None = None
    field_of_study: str | None = None
    start: YearMonth | None = None
    end: YearMonth | None = None
    gpa: str | None = None


class WorkExperience(_Strict):
    company: str
    title: str
    location: str | None = None
    start: YearMonth | None = None
    end: YearMonth | None = None  # None + current=True means ongoing
    current: bool = False
    highlights: list[str] = Field(default_factory=list)
    technologies: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_dates(self) -> WorkExperience:
        if self.start and self.end and self.end < self.start:
            raise ValueError(f"end date {self.end} is before start date {self.start}")
        if self.current and self.end:
            raise ValueError("a current position cannot have an end date")
        return self


class WorkAuthorization(_Strict):
    """Explicit work-authorization facts. ``None`` means unknown — never guessed."""

    authorized_countries: list[str] = Field(default_factory=list)
    requires_sponsorship: bool | None = None
    notes: str | None = None

    def is_authorized_in(self, country: str) -> bool | None:
        wanted = _normalize_country(country)
        if any(_normalize_country(c) == wanted for c in self.authorized_countries):
            return True
        return None  # absence is *unknown*, not "no"


class JobPreferences(_Strict):
    desired_titles: list[str] = Field(default_factory=list)
    excluded_titles: list[str] = Field(default_factory=list)
    desired_locations: list[str] = Field(default_factory=list)
    remote_preferences: list[RemoteType] = Field(default_factory=list)
    minimum_salary: int | None = Field(default=None, ge=0)
    salary_currency: str = "USD"
    employment_types: list[EmploymentType] = Field(default_factory=list)
    industries_of_interest: list[str] = Field(default_factory=list)
    industries_to_avoid: list[str] = Field(default_factory=list)
    willing_to_relocate: bool | None = None
    earliest_start_date: date | None = None


class Links(_Strict):
    linkedin: HttpUrl | None = None
    github: HttpUrl | None = None
    portfolio: HttpUrl | None = None
    other: list[HttpUrl] = Field(default_factory=list)


class Profile(_Strict):
    full_name: str | None = None
    preferred_first_name: str | None = None
    email: EmailStr | None = None
    phone: str | None = None
    location: Location = Field(default_factory=Location)
    links: Links = Field(default_factory=Links)
    headline: str | None = None
    summary: str | None = None
    years_of_experience: float | None = Field(default=None, ge=0, le=60)
    skills: list[str] = Field(default_factory=list)
    certifications: list[str] = Field(default_factory=list)
    education: list[Education] = Field(default_factory=list)
    work_history: list[WorkExperience] = Field(default_factory=list)
    work_authorization: WorkAuthorization = Field(default_factory=WorkAuthorization)
    preferences: JobPreferences = Field(default_factory=JobPreferences)

    @field_validator("phone")
    @classmethod
    def _validate_phone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        digits = [c for c in value if c.isdigit()]
        if not 7 <= len(digits) <= 15:
            raise ValueError("phone must contain 7-15 digits")
        return value

    @field_validator("skills")
    @classmethod
    def _dedupe_skills(cls, value: list[str]) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for skill in value:
            key = skill.strip().lower()
            if key and key not in seen:
                seen.add(key)
                out.append(skill.strip())
        return out

    # --- derived helpers ---------------------------------------------------
    @property
    def first_name(self) -> str | None:
        if self.preferred_first_name:
            return self.preferred_first_name
        if self.full_name:
            return self.full_name.split()[0]
        return None

    @property
    def legal_first_name(self) -> str | None:
        return self.full_name.split()[0] if self.full_name else None

    @property
    def last_name(self) -> str | None:
        if self.full_name and len(self.full_name.split()) > 1:
            return self.full_name.split()[-1]
        return None

    @property
    def current_job(self) -> WorkExperience | None:
        current = [w for w in self.work_history if w.current]
        if current:
            return current[0]
        return None

    @property
    def highest_education(self) -> EducationLevel | None:
        levels = [e.level for e in self.education if e.level is not None]
        return max(levels, key=lambda lvl: lvl.rank) if levels else None

    def missing_fields(self) -> list[str]:
        """Human-readable list of important unknowns the user should fill in."""
        checks: dict[str, object] = {
            "full_name": self.full_name,
            "email": self.email,
            "phone": self.phone,
            "location.city": self.location.city,
            "location.state": self.location.state,
            "location.country": self.location.country,
            "links.linkedin": self.links.linkedin,
            "years_of_experience": self.years_of_experience,
            "skills": self.skills,
            "education": self.education,
            "work_history": self.work_history,
            "work_authorization.authorized_countries": (
                self.work_authorization.authorized_countries
            ),
            "work_authorization.requires_sponsorship": (
                self.work_authorization.requires_sponsorship
            ),
            "preferences.desired_titles": self.preferences.desired_titles,
            "preferences.desired_locations": self.preferences.desired_locations,
            "preferences.remote_preferences": self.preferences.remote_preferences,
            "preferences.minimum_salary": self.preferences.minimum_salary,
            "preferences.employment_types": self.preferences.employment_types,
        }
        return [name for name, value in checks.items() if value in (None, [], "")]


_COUNTRY_ALIASES = {
    "us": "united states",
    "usa": "united states",
    "u s": "united states",
    "u s a": "united states",
    "united states of america": "united states",
    "america": "united states",
    "uk": "united kingdom",
    "great britain": "united kingdom",
}


def _normalize_country(name: str) -> str:
    key = " ".join(name.lower().replace(".", " ").split())
    return _COUNTRY_ALIASES.get(key, key)


def load_profile(path: Path) -> Profile:
    """Load and validate a profile JSON file."""
    if not path.exists():
        raise ProfileError(
            f"Profile not found at {path}",
            hint="Run `job-assistant init` and edit data/profile.json.",
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ProfileError(f"Profile {path} is not valid JSON: {exc}") from exc
    data.pop("$comment", None)
    try:
        return Profile.model_validate(data)
    except ValidationError as exc:
        problems = "\n".join(
            f"  - {'.'.join(str(p) for p in err['loc']) or '<root>'}: {err['msg']}"
            for err in exc.errors()
        )
        raise ProfileError(f"Profile {path} is invalid:\n{problems}") from exc
