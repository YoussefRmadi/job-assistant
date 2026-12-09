"""Combine component scores into an explainable 0-100 fit score."""

from __future__ import annotations

from collections.abc import Iterable

from job_assistant.matching.scorers import SCORERS, ScoringContext, excluded_title_hit
from job_assistant.matching.skills import normalize_skills
from job_assistant.matching.weights import ScoringWeights
from job_assistant.models.job import JobRecord
from job_assistant.models.match import MatchResult
from job_assistant.models.profile import Profile


def candidate_skills(profile: Profile, resume_skills: Iterable[str] = ()) -> set[str]:
    """Every skill the candidate has actually listed (profile, work history, resume)."""
    names: list[str] = list(profile.skills) + list(resume_skills)
    for job in profile.work_history:
        names.extend(job.technologies)
    return normalize_skills(names)


class MatchEngine:
    def __init__(self, weights: ScoringWeights | None = None) -> None:
        self.weights = weights or ScoringWeights()

    def score(
        self, profile: Profile, job: JobRecord, resume_skills: Iterable[str] = ()
    ) -> MatchResult:
        ctx = ScoringContext(
            profile=profile,
            candidate_skills=candidate_skills(profile, resume_skills),
            job=job,
            weights=self.weights,
        )
        components = [scorer(ctx) for scorer in SCORERS]
        applicable = [c for c in components if c.applicable and c.weight > 0]
        total_weight = sum(c.weight for c in applicable)
        raw = (
            sum(c.weight * (c.score or 0.0) for c in applicable) / total_weight
            if total_weight
            else 0.0
        )
        score = round(raw * 100)

        caps: list[str] = []
        hit = excluded_title_hit(profile, job.title)
        if hit:
            score = min(score, self.weights.excluded_title_cap)
            caps.append(
                f"Title contains excluded term '{hit}' "
                f"(score capped at {self.weights.excluded_title_cap})"
            )
        industry = next((c for c in components if c.name == "industry"), None)
        if industry and industry.score == 0.0:
            score = min(score, self.weights.avoided_industry_cap)
            caps.append(f"Avoided industry (score capped at {self.weights.avoided_industry_cap})")

        return MatchResult(
            score=max(0, min(100, score)),
            components=components,
            strengths=[s for c in components for s in c.strengths],
            gaps=[g for c in components for g in c.gaps],
            unknowns=[u for c in components for u in c.unknowns],
            caps=caps,
        )
