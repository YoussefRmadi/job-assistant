"""Individual, explainable scoring components.

Each scorer returns a :class:`ComponentScore` with a 0..1 score (or ``None`` when the user
has expressed no preference, which excludes the component) plus human-readable reasons.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from job_assistant.matching.weights import ScoringWeights
from job_assistant.models.enums import EmploymentType, RemoteType
from job_assistant.models.job import JobRecord
from job_assistant.models.match import ComponentScore
from job_assistant.models.profile import Profile
from job_assistant.utils.text import normalize_text, normalize_title

_SENIORITY = {
    "senior",
    "sr",
    "junior",
    "jr",
    "lead",
    "staff",
    "principal",
    "i",
    "ii",
    "iii",
    "iv",
    "entry",
    "level",
    "mid",
    "associate",
}
_TITLE_SYNONYMS = {
    "developer": "engineer",
    "dev": "engineer",
    "swe": "software engineer",
    "programmer": "engineer",
    "sde": "software engineer",
}
_SENIOR_TITLE = re.compile(r"\b(senior|sr|staff|principal|lead|head|director)\b")


@dataclass(frozen=True)
class ScoringContext:
    profile: Profile
    candidate_skills: set[str]
    job: JobRecord
    weights: ScoringWeights

    def weight(self, name: str) -> float:
        return float(getattr(self.weights.components, name))

    def unknown(self, name: str, note: str) -> ComponentScore:
        return ComponentScore(
            name=name,
            weight=self.weight(name),
            score=self.weights.unknown_component_score,
            unknowns=[note],
        )

    def excluded(self, name: str, note: str | None = None) -> ComponentScore:
        return ComponentScore(
            name=name, weight=self.weight(name), score=None, unknowns=[note] if note else []
        )


def _title_tokens(title: str) -> set[str]:
    words = normalize_title(title).split()
    mapped: list[str] = []
    for word in words:
        mapped.extend(_TITLE_SYNONYMS.get(word, word).split())
    return {w for w in mapped if w not in _SENIORITY}


def _contains_phrase(haystack: str, phrase: str) -> bool:
    phrase = normalize_text(phrase)
    return (
        bool(phrase)
        and re.search(rf"\b{re.escape(phrase)}\b", normalize_text(haystack)) is not None
    )


def excluded_title_hit(profile: Profile, title: str) -> str | None:
    for excluded in profile.preferences.excluded_titles:
        if _contains_phrase(title, excluded):
            return excluded
    return None


def score_title(ctx: ScoringContext) -> ComponentScore:
    desired = ctx.profile.preferences.desired_titles
    if not desired:
        return ctx.excluded("title", "Add preferences.desired_titles to score title relevance")
    job_tokens = _title_tokens(ctx.job.title)
    best, best_title = 0.0, desired[0]
    for want in desired:
        want_tokens = _title_tokens(want)
        if not want_tokens:
            continue
        overlap = len(job_tokens & want_tokens) / len(want_tokens)
        if _contains_phrase(ctx.job.title, want):
            overlap = 1.0
        if overlap > best:
            best, best_title = overlap, want
    result = ComponentScore(name="title", weight=ctx.weight("title"), score=round(best, 3))
    if best >= 0.99:
        result.strengths.append(f"Title matches your target '{best_title}'")
    elif best >= 0.5:
        result.strengths.append(f"Title partially matches '{best_title}'")
    else:
        result.gaps.append(f"Title '{ctx.job.title}' is not close to your desired titles")
    years = ctx.profile.years_of_experience
    if _SENIOR_TITLE.search(normalize_text(ctx.job.title)) and years is not None and years < 5:
        result.gaps.append(f"Senior-level title; your profile lists {years:g} years of experience")
    return result


def _skill_component(
    ctx: ScoringContext, name: str, skills: list[str], label: str
) -> ComponentScore:
    if not skills:
        return ctx.excluded(name)
    matched = [s for s in skills if s in ctx.candidate_skills]
    missing = [s for s in skills if s not in ctx.candidate_skills]
    result = ComponentScore(
        name=name, weight=ctx.weight(name), score=round(len(matched) / len(skills), 3)
    )
    for skill in matched:
        result.strengths.append(f"{skill} matches {label} skill")
    for skill in missing:
        if label == "required":
            result.gaps.append(f"{skill} required but not in your profile/resume")
        else:
            result.gaps.append(f"{skill} preferred but not in your profile/resume")
    return result


def score_required_skills(ctx: ScoringContext) -> ComponentScore:
    return _skill_component(
        ctx, "required_skills", ctx.job.requirements.required_skills, "required"
    )


def score_preferred_skills(ctx: ScoringContext) -> ComponentScore:
    return _skill_component(
        ctx, "preferred_skills", ctx.job.requirements.preferred_skills, "preferred"
    )


def score_experience(ctx: ScoringContext) -> ComponentScore:
    need = ctx.job.requirements.min_years_experience
    have = ctx.profile.years_of_experience
    if need is None:
        return ctx.excluded("experience")
    if have is None:
        return ctx.unknown(
            "experience", f"Job asks for {need:g}+ years; set years_of_experience in your profile"
        )
    result = ComponentScore(name="experience", weight=ctx.weight("experience"), score=1.0)
    if have >= need:
        result.strengths.append(f"{have:g} years of experience meets the {need:g}+ requirement")
        return result
    shortfall = (need - have) / max(need, 1)
    result.score = round(max(ctx.weights.experience_shortfall_floor, 1 - shortfall), 3)
    result.gaps.append(f"Asks for {need:g}+ years of experience; you have {have:g}")
    return result


def score_education(ctx: ScoringContext) -> ComponentScore:
    need = ctx.job.requirements.education_level
    if need is None:
        return ctx.excluded("education")
    have = ctx.profile.highest_education
    if have is None:
        return ctx.unknown(
            "education", f"Job mentions a {need.value} degree; add education.level to profile"
        )
    result = ComponentScore(name="education", weight=ctx.weight("education"), score=1.0)
    if have.rank >= need.rank:
        result.strengths.append(f"Your {have.value} degree meets the {need.value} requirement")
    else:
        result.score = 0.3  # postings often accept "or equivalent experience"
        result.gaps.append(f"Mentions a {need.value} degree; your highest is {have.value}")
    return result


def _is_remote_job(job: JobRecord) -> bool:
    return job.requirements.remote_type == RemoteType.REMOTE or bool(
        job.location and re.search(r"\bremote\b", job.location, re.IGNORECASE)
    )


def score_location(ctx: ScoringContext) -> ComponentScore:
    desired = ctx.profile.preferences.desired_locations
    remote_ok = RemoteType.REMOTE in ctx.profile.preferences.remote_preferences
    if _is_remote_job(ctx.job) and (remote_ok or not desired):
        result = ComponentScore(name="location", weight=ctx.weight("location"), score=1.0)
        result.strengths.append("Remote role — location is not a constraint")
        return result
    if not desired:
        return ctx.excluded("location", "Add preferences.desired_locations to score location")
    if not ctx.job.location:
        return ctx.unknown("location", "Job location not stated")
    job_loc = normalize_text(ctx.job.location)
    for want in desired:
        city = normalize_text(want.split(",")[0])
        if city and re.search(rf"\b{re.escape(city)}\b", job_loc):
            result = ComponentScore(name="location", weight=ctx.weight("location"), score=1.0)
            result.strengths.append(f"Location {ctx.job.location} matches '{want}'")
            return result
    for want in desired:
        parts = [p.strip() for p in want.split(",")]
        if (
            len(parts) > 1
            and parts[-1]
            and re.search(rf"\b{re.escape(normalize_text(parts[-1]))}\b", job_loc)
        ):
            result = ComponentScore(name="location", weight=ctx.weight("location"), score=0.6)
            result.strengths.append(f"Location {ctx.job.location} is in your region ({parts[-1]})")
            return result
    result = ComponentScore(name="location", weight=ctx.weight("location"), score=0.0)
    result.gaps.append(f"Location {ctx.job.location} is not in your desired locations")
    return result


def score_remote(ctx: ScoringContext) -> ComponentScore:
    prefs = ctx.profile.preferences.remote_preferences
    if not prefs:
        return ctx.excluded("remote", "Add preferences.remote_preferences to score work mode")
    job_type = ctx.job.requirements.remote_type
    if job_type == RemoteType.UNKNOWN and _is_remote_job(ctx.job):
        job_type = RemoteType.REMOTE
    if job_type == RemoteType.UNKNOWN:
        return ctx.unknown("remote", "Remote/hybrid/on-site policy not stated")
    result = ComponentScore(name="remote", weight=ctx.weight("remote"), score=1.0)
    if job_type in prefs:
        result.strengths.append(f"{job_type.value.title()} work matches your preference")
    elif job_type == RemoteType.HYBRID:
        result.score = 0.5
        result.gaps.append("Hybrid role; you prefer " + "/".join(p.value for p in prefs))
    else:
        result.score = 0.0
        result.gaps.append(
            f"{job_type.value.title()} role; you prefer " + "/".join(p.value for p in prefs)
        )
    return result


def score_employment_type(ctx: ScoringContext) -> ComponentScore:
    prefs = ctx.profile.preferences.employment_types
    if not prefs:
        return ctx.excluded("employment_type")
    job_type = ctx.job.requirements.employment_type
    if job_type == EmploymentType.UNKNOWN:
        return ctx.unknown("employment_type", "Employment type not stated")
    result = ComponentScore(
        name="employment_type",
        weight=ctx.weight("employment_type"),
        score=1.0 if job_type in prefs else 0.0,
    )
    label = job_type.value.replace("_", "-")
    if job_type in prefs:
        result.strengths.append(f"{label} matches your employment preference")
    else:
        result.gaps.append(
            f"{label} role; you want " + ", ".join(p.value.replace("_", "-") for p in prefs)
        )
    return result


def score_salary(ctx: ScoringContext) -> ComponentScore:
    minimum = ctx.profile.preferences.minimum_salary
    if minimum is None:
        return ctx.excluded("salary")
    salary = ctx.job.requirements.salary
    if salary is None:
        return ctx.unknown("salary", "Salary not listed")
    lo, hi = salary.annualized()
    top = hi if hi is not None else lo
    if top is None:
        return ctx.unknown("salary", "Salary not listed")
    result = ComponentScore(name="salary", weight=ctx.weight("salary"), score=1.0)
    if top >= minimum:
        result.strengths.append(f"Salary range {salary.display()} reaches your minimum {minimum:,}")
    else:
        result.score = round(max(0.0, top / minimum - 0.2), 3)
        result.gaps.append(f"Top of range ({top:,}/yr) is below your minimum {minimum:,}")
    return result


def score_industry(ctx: ScoringContext) -> ComponentScore:
    prefs = ctx.profile.preferences
    if not prefs.industries_of_interest and not prefs.industries_to_avoid:
        return ctx.excluded("industry")
    haystack = " ".join(
        filter(None, [ctx.job.requirements.industry, ctx.job.company, ctx.job.description[:4000]])
    )
    for avoid in prefs.industries_to_avoid:
        if _contains_phrase(haystack, avoid):
            result = ComponentScore(name="industry", weight=ctx.weight("industry"), score=0.0)
            result.gaps.append(f"Posting mentions '{avoid}', an industry you avoid")
            return result
    for interest in prefs.industries_of_interest:
        if _contains_phrase(haystack, interest):
            result = ComponentScore(name="industry", weight=ctx.weight("industry"), score=1.0)
            result.strengths.append(f"Industry matches your interest in '{interest}'")
            return result
    return ctx.excluded("industry")


SCORERS = [
    score_title,
    score_required_skills,
    score_preferred_skills,
    score_experience,
    score_education,
    score_location,
    score_remote,
    score_employment_type,
    score_salary,
    score_industry,
]
