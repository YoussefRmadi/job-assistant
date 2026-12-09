"""High-level LLM operations used by the rest of the app.

Every operation is grounded (see :mod:`job_assistant.llm.grounding`) and every output is
validated; free-form writing is additionally checked for ungrounded skill claims.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ValidationError

from job_assistant.errors import LLMResponseFormatError
from job_assistant.llm.base import LLMMessage, LLMProvider, LLMRequest
from job_assistant.llm.grounding import Grounding, ungrounded_skills
from job_assistant.llm.prompts import (
    COVER_LETTER_SYSTEM,
    EXTRACTION_SCHEMA,
    EXTRACTION_SYSTEM,
    FIT_SYSTEM,
    REQUIRES_USER_INPUT,
    SCREENING_SCHEMA,
    SCREENING_SYSTEM,
    grounded_user_prompt,
)
from job_assistant.matching.skills import normalize_skill, skill_in_text
from job_assistant.models.enums import EducationLevel
from job_assistant.models.match import MatchResult
from job_assistant.utils.logging import get_logger

log = get_logger(__name__)


class _Extraction(BaseModel):
    required_skills: list[str]
    preferred_skills: list[str]
    min_years_experience: float | None
    education_level: EducationLevel | None
    industry: str | None


class _Screening(BaseModel):
    answer: str | None
    requires_user_input: bool
    reason: str
    evidence: list[str]


@dataclass
class LLMExtraction:
    required_skills: list[str]
    preferred_skills: list[str]
    min_years_experience: float | None
    education_level: EducationLevel | None
    industry: str | None
    dropped_ungrounded: list[str] = field(default_factory=list)


@dataclass
class DraftResult:
    """A generated draft. ``text is None`` means the user must answer themselves."""

    text: str | None
    requires_user_input: bool
    reason: str = ""
    evidence: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _parse_json(text: str) -> Any:
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise LLMResponseFormatError("Model did not return a JSON object.")
    try:
        return json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise LLMResponseFormatError(f"Model returned invalid JSON: {exc}") from exc


def _is_sentinel(text: str) -> bool:
    return text.strip().strip(".").upper() == REQUIRES_USER_INPUT or (
        REQUIRES_USER_INPUT in text and len(text.strip()) < 80
    )


class LLMService:
    def __init__(self, provider: LLMProvider, *, max_tokens: int = 16000) -> None:
        self.provider = provider
        self.max_tokens = max_tokens

    @property
    def available(self) -> bool:
        return self.provider.available

    def _call(
        self, system: str, user: str, *, purpose: str, schema: dict[str, Any] | None = None
    ) -> str:
        request = LLMRequest(
            system=system,
            messages=[LLMMessage("user", user)],
            max_tokens=self.max_tokens,
            json_schema=schema,
            purpose=purpose,
        )
        return self.provider.complete(request).text

    def _call_json[T: BaseModel](
        self, system: str, user: str, *, purpose: str, schema: dict[str, Any], model: type[T]
    ) -> T:
        last_error: Exception | None = None
        for _attempt in range(2):
            text = self._call(system, user, purpose=purpose, schema=schema)
            try:
                return model.model_validate(_parse_json(text))
            except (LLMResponseFormatError, ValidationError) as exc:
                last_error = exc
                log.warning("llm_bad_json", purpose=purpose, error=type(exc).__name__)
        raise LLMResponseFormatError(f"Model output for {purpose} was not valid: {last_error}")

    # --- extraction -------------------------------------------------------
    def extract_requirements(self, title: str, description: str) -> LLMExtraction:
        user = (
            f"<job_posting>\nTitle: {title}\n\n{description[:30000]}\n</job_posting>\n\n"
            "Extract the requirements."
        )
        result = self._call_json(
            EXTRACTION_SYSTEM,
            user,
            purpose="extract_requirements",
            schema=EXTRACTION_SCHEMA,
            model=_Extraction,
        )
        dropped: list[str] = []

        def grounded(skills: list[str]) -> list[str]:
            kept: list[str] = []
            for skill in skills:
                if skill_in_text(skill, description):
                    canonical = normalize_skill(skill)
                    if canonical not in kept:
                        kept.append(canonical)
                else:
                    dropped.append(skill)
            return kept

        required = grounded(result.required_skills)
        preferred = [s for s in grounded(result.preferred_skills) if s not in required]
        if dropped:
            log.info("llm_extraction_dropped_ungrounded", count=len(dropped))
        return LLMExtraction(
            required,
            preferred,
            result.min_years_experience,
            result.education_level,
            result.industry,
            dropped,
        )

    # --- writing ----------------------------------------------------------
    def explain_fit(self, grounding: Grounding, match: MatchResult) -> str:
        breakdown = json.dumps(
            {
                "score": match.score,
                "strengths": match.strengths,
                "gaps": match.gaps,
                "unknowns": match.unknowns,
            },
            indent=1,
        )
        user = grounded_user_prompt(
            grounding.render(),
            f"Computed score breakdown:\n{breakdown}\n\nWrite the fit explanation.",
        )
        text = self._call(FIT_SYSTEM, user, purpose="fit_explanation").strip()
        return "" if _is_sentinel(text) else text

    def draft_cover_letter(self, grounding: Grounding) -> DraftResult:
        user = grounded_user_prompt(grounding.render(), "Draft the cover letter.")
        text = self._call(COVER_LETTER_SYSTEM, user, purpose="cover_letter").strip()
        if _is_sentinel(text):
            return DraftResult(None, True, "Not enough grounded information for a cover letter.")
        warnings = [
            f"Mentions '{s}', which is not in your profile or resume — remove or verify."
            for s in ungrounded_skills(text, grounding)
        ]
        return DraftResult(text, False, "LLM draft — review before use.", warnings=warnings)

    def draft_screening_answer(
        self, grounding: Grounding, question: str, options: list[str] | None = None
    ) -> DraftResult:
        task = f"Screening question: {question!r}"
        if options:
            task += f"\nAllowed options (answer must be exactly one of them): {options}"
        user = grounded_user_prompt(grounding.render(), task)
        result = self._call_json(
            SCREENING_SYSTEM,
            user,
            purpose="screening_answer",
            schema=SCREENING_SCHEMA,
            model=_Screening,
        )
        answer = (result.answer or "").strip()
        if result.requires_user_input or not answer or _is_sentinel(answer):
            return DraftResult(None, True, result.reason or "Requires your input.")
        if options and answer not in options:
            return DraftResult(None, True, "Model answer did not match an allowed option.")
        warnings = [
            f"Mentions '{s}', which is not in your profile or resume — verify."
            for s in ungrounded_skills(answer, grounding)
        ]
        return DraftResult(answer, False, result.reason, result.evidence, warnings)
