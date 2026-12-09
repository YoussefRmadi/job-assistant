"""Combine source metadata, heuristic extraction and (optionally) grounded LLM extraction."""

from __future__ import annotations

from job_assistant.errors import LLMError
from job_assistant.extraction.heuristic import extract_requirements
from job_assistant.llm.service import LLMService
from job_assistant.models.enums import EmploymentType, RemoteType
from job_assistant.models.job import JobRequirements, RawJobPosting
from job_assistant.utils.logging import get_logger

log = get_logger(__name__)


def build_requirements(raw: RawJobPosting, llm: LLMService | None = None) -> JobRequirements:
    """Heuristics first; structured source fields override; LLM refines skills if enabled.

    LLM failures degrade gracefully to the heuristic result (and are logged).
    """
    req = extract_requirements(raw.description, title=raw.title, location=raw.location)
    updates: dict[str, object] = {}
    if raw.remote_type and raw.remote_type != RemoteType.UNKNOWN:
        updates["remote_type"] = raw.remote_type
    if raw.employment_type and raw.employment_type != EmploymentType.UNKNOWN:
        updates["employment_type"] = raw.employment_type
    if raw.salary is not None:
        updates["salary"] = raw.salary
    req = req.model_copy(update=updates)

    if llm is None or not llm.available:
        return req
    try:
        extracted = llm.extract_requirements(raw.title, raw.description)
    except LLMError as exc:
        log.warning("llm_extraction_failed", error=str(exc))
        return req
    required = extracted.required_skills or req.required_skills
    preferred = [
        s for s in (extracted.preferred_skills or req.preferred_skills) if s not in required
    ]
    return req.model_copy(
        update={
            "required_skills": required,
            "preferred_skills": preferred,
            "min_years_experience": extracted.min_years_experience
            if extracted.min_years_experience is not None
            else req.min_years_experience,
            "education_level": extracted.education_level or req.education_level,
            "industry": extracted.industry or req.industry,
            "extraction_method": "llm+heuristic",
        }
    )
