"""Decide what (if anything) to put in each application field.

Rules, in priority order:

* Sensitive / legally significant questions are filled ONLY from an explicit stored
  answer marked AUTO_APPROVED, or — for work authorization / sponsorship — from an
  explicit profile fact when the question is an unambiguous yes/no. Otherwise flagged.
* Profile-backed fields (name, email, links, education, ...) come from the profile only.
  Missing profile data is flagged, never guessed.
* Other screening questions use answer memory (policy decides fill vs draft vs never).
* Open-ended questions may get an LLM draft, which is always marked DRAFT for review.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from job_assistant.answers.classifier import QuestionCategory, classify_question, is_sensitive
from job_assistant.answers.memory import AnswerMemory, RememberedAnswer
from job_assistant.errors import LLMError
from job_assistant.llm.grounding import Grounding
from job_assistant.llm.service import LLMService
from job_assistant.models.enums import AnswerPolicy
from job_assistant.models.forms import (
    DecisionStatus,
    FieldDecision,
    FieldKind,
    FormField,
    ValueSource,
)
from job_assistant.models.profile import Profile
from job_assistant.utils.logging import get_logger
from job_assistant.utils.text import normalize_text

log = get_logger(__name__)

Q = QuestionCategory
_CHOICE_KINDS = {FieldKind.SELECT, FieldKind.RADIO, FieldKind.COMBOBOX}
_LLM_CATEGORIES = {Q.WHY_COMPANY, Q.WHY_ROLE, Q.OPEN_ENDED, Q.OTHER, Q.ADDITIONAL_INFO}
_YES = {"yes", "y", "true", "i am", "i do", "i will"}
_NO = {"no", "n", "false", "i am not", "i do not", "i will not"}


# --- option matching ---------------------------------------------------------
def yes_no_options(options: list[str]) -> tuple[str, str] | None:
    """Return (yes_label, no_label) if the options are a plain yes/no pair."""
    yes = [o for o in options if normalize_text(o) in _YES or normalize_text(o).startswith("yes")]
    no = [o for o in options if normalize_text(o) in _NO or normalize_text(o).startswith("no")]
    meaningful = [
        o for o in options if normalize_text(o) not in ("", "select", "select one", "please select")
    ]
    if len(yes) == 1 and len(no) == 1 and len(meaningful) == 2:
        return yes[0], no[0]
    return None


def _numeric_range(option: str) -> tuple[float, float] | None:
    text = normalize_text(option)
    nums = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", text)]
    if not nums:
        return None
    if "less than" in text or "under" in text or text.startswith("<"):
        return (0.0, nums[0])
    if "+" in option or "more" in text or "over" in text or "or more" in text:
        return (nums[0], float("inf"))
    if len(nums) >= 2:
        return (nums[0], nums[1])
    return (nums[0], nums[0])


def match_option(value: str, options: list[str]) -> str | None:
    """Map a desired value onto one of the field's options, or None if not confident."""
    if not options:
        return value
    wanted = normalize_text(value)
    normalized = {opt: normalize_text(opt) for opt in options}
    for opt, norm in normalized.items():
        if norm == wanted:
            return opt
    if wanted in _YES or wanted in _NO:
        pair = yes_no_options(options)
        if pair:
            return pair[0] if wanted in _YES else pair[1]
    try:
        number = float(value)
    except ValueError:
        number = None
    if number is not None:
        for opt in options:
            bounds = _numeric_range(opt)
            if bounds and bounds[0] <= number <= bounds[1]:
                return opt
        return None
    prefix = [opt for opt, norm in normalized.items() if norm.startswith(wanted) and wanted]
    if len(prefix) == 1:
        return prefix[0]
    # e.g. "United States +1" vs "United States Minor Outlying Islands": prefer the option
    # whose remainder after the wanted text has no letters.
    exactish = [opt for opt in prefix if not re.search(r"[a-z]", normalized[opt][len(wanted) :])]
    if len(exactish) == 1:
        return exactish[0]
    contains = [
        opt
        for opt, norm in normalized.items()
        if wanted and (wanted in norm or (len(norm) > 3 and norm in wanted))
    ]
    if len(contains) == 1:
        return contains[0]
    return None


def _country_in_question(label: str, default: str | None) -> str | None:
    text = normalize_text(label)
    if re.search(r"\b(united states|u s|us|usa|america)\b", text):
        return "United States"
    for country in (
        "canada",
        "united kingdom",
        "uk",
        "germany",
        "india",
        "australia",
        "ireland",
        "france",
        "netherlands",
        "singapore",
        "mexico",
        "brazil",
    ):
        if re.search(rf"\b{country}\b", text):
            return country
    return default


# --- mapper ------------------------------------------------------------------
@dataclass
class MaterialPaths:
    resume: Path | None = None
    cover_letter_file: Path | None = None
    cover_letter_text: str | None = None


class FieldMapper:
    def __init__(
        self,
        profile: Profile,
        memory: AnswerMemory,
        materials: MaterialPaths,
        *,
        llm: LLMService | None = None,
        grounding: Grounding | None = None,
        use_llm_drafts: bool = True,
    ) -> None:
        self.profile = profile
        self.memory = memory
        self.materials = materials
        self.llm = llm if (llm is not None and llm.available and use_llm_drafts) else None
        self.grounding = grounding

    # public ------------------------------------------------------------------
    def map_fields(self, fields: list[FormField]) -> list[FieldDecision]:
        decisions = [self.map_field(f) for f in fields]
        log.info(
            "fields_mapped",
            total=len(decisions),
            filled=sum(d.status == DecisionStatus.FILLED for d in decisions),
            draft=sum(d.status == DecisionStatus.DRAFT for d in decisions),
            review=sum(d.status == DecisionStatus.NEEDS_REVIEW for d in decisions),
            sensitive=sum(d.status == DecisionStatus.SENSITIVE for d in decisions),
        )
        return decisions

    def map_field(self, field: FormField) -> FieldDecision:
        category = classify_question(
            field.label, hint=field.hint_category, long_text=field.kind == FieldKind.TEXTAREA
        )
        if field.kind == FieldKind.FILE:
            return self._file(field, category)
        if is_sensitive(category):
            return self._sensitive(field, category)
        profile_value = self._profile_value(category)
        if profile_value is not _NOT_PROFILE:
            return self._from_profile(field, category, profile_value)
        remembered = self.memory.lookup(field.label, category)
        if remembered is not None:
            return self._from_memory(field, category, remembered)
        if category == Q.COVER_LETTER and self.materials.cover_letter_text:
            return self._decision(
                field,
                category,
                DecisionStatus.DRAFT,
                ValueSource.LLM_DRAFT,
                self.materials.cover_letter_text,
                "Generated cover letter — review before submitting",
            )
        if field.kind == FieldKind.CHECKBOX:
            return self._unanswered(field, category, "Checkbox with no stored answer")
        if (
            category in _LLM_CATEGORIES
            and self.llm is not None
            and self.grounding is not None
            and (field.required or field.kind == FieldKind.TEXTAREA)
        ):
            return self._llm_draft(field, category)
        return self._unanswered(field, category, "No stored answer for this question")

    # helpers -----------------------------------------------------------------
    @staticmethod
    def _decision(
        field: FormField,
        category: QuestionCategory,
        status: DecisionStatus,
        source: ValueSource,
        value: str | None,
        reason: str,
        saved_answer_id: int | None = None,
    ) -> FieldDecision:
        return FieldDecision(
            field=field,
            category=category.value,
            status=status,
            source=source,
            value=value,
            reason=reason,
            saved_answer_id=saved_answer_id,
            sensitive=is_sensitive(category),
        )

    def _unanswered(
        self, field: FormField, category: QuestionCategory, reason: str
    ) -> FieldDecision:
        if not field.required:
            return self._decision(
                field,
                category,
                DecisionStatus.SKIPPED,
                ValueSource.NONE,
                None,
                f"Optional — {reason.lower()}",
            )
        return self._decision(
            field, category, DecisionStatus.NEEDS_REVIEW, ValueSource.NONE, None, reason
        )

    def _fit_to_options(
        self,
        field: FormField,
        category: QuestionCategory,
        value: str,
        status: DecisionStatus,
        source: ValueSource,
        reason: str,
        saved_answer_id: int | None = None,
    ) -> FieldDecision:
        if field.kind in _CHOICE_KINDS or (field.kind == FieldKind.CHECKBOX_GROUP):
            chosen = match_option(value, field.options)
            if chosen is None:
                return self._decision(
                    field,
                    category,
                    DecisionStatus.NEEDS_REVIEW,
                    source,
                    None,
                    f"Stored value '{value}' does not match any option",
                    saved_answer_id,
                )
            value = chosen
        return self._decision(field, category, status, source, value, reason, saved_answer_id)

    # files -------------------------------------------------------------------
    def _file(self, field: FormField, category: QuestionCategory) -> FieldDecision:
        if category == Q.RESUME_UPLOAD:
            path = self.materials.resume
            if path is not None and path.exists():
                return self._decision(
                    field,
                    category,
                    DecisionStatus.FILLED,
                    ValueSource.RESUME_FILE,
                    str(path),
                    "Active resume (original file)",
                )
            return self._decision(
                field,
                category,
                DecisionStatus.NEEDS_REVIEW,
                ValueSource.NONE,
                None,
                "No resume imported — run `resume import`",
            )
        if category == Q.COVER_LETTER:
            path = self.materials.cover_letter_file
            if path is not None and path.exists():
                return self._decision(
                    field,
                    category,
                    DecisionStatus.DRAFT,
                    ValueSource.COVER_LETTER_FILE,
                    str(path),
                    "Generated cover letter — review before submitting",
                )
            return self._unanswered(field, category, "No cover letter prepared")
        return self._unanswered(field, category, "Unrecognized file upload")

    # sensitive ---------------------------------------------------------------
    def _sensitive(self, field: FormField, category: QuestionCategory) -> FieldDecision:
        remembered = self.memory.lookup(field.label, category)
        if remembered is not None:
            if remembered.policy == AnswerPolicy.AUTO_APPROVED:
                return self._fit_to_options(
                    field,
                    category,
                    remembered.answer,
                    DecisionStatus.FILLED,
                    ValueSource.ANSWER_MEMORY,
                    f"Sensitive — your stored AUTO_APPROVED answer ({remembered.match} match)",
                    remembered.id,
                )
            suggestion = (
                f" Suggested from memory: '{remembered.answer}'."
                if remembered.policy == AnswerPolicy.REVIEW_REQUIRED
                else ""
            )
            return self._decision(
                field,
                category,
                DecisionStatus.SENSITIVE,
                ValueSource.ANSWER_MEMORY,
                None,
                f"Sensitive — stored answer is {remembered.policy.value}." + suggestion,
                remembered.id,
            )
        if category == Q.WORK_AUTHORIZATION:
            return self._work_authorization(field, category)
        if category == Q.SPONSORSHIP:
            return self._sponsorship(field, category)
        return self._decision(
            field,
            category,
            DecisionStatus.SENSITIVE,
            ValueSource.NONE,
            None,
            f"Sensitive ({category.value}) — answer manually, or store an explicit answer with "
            f"`answers add --category {category.value} --policy auto_approved`",
        )

    def _yes_no_field(self, field: FormField) -> bool:
        if field.kind in _CHOICE_KINDS:
            return not field.options or yes_no_options(field.options) is not None
        return field.kind in (FieldKind.TEXT, FieldKind.CHECKBOX)

    def _work_authorization(self, field: FormField, category: QuestionCategory) -> FieldDecision:
        country = _country_in_question(field.label, self.profile.location.country)
        auth = self.profile.work_authorization.is_authorized_in(country) if country else None
        if auth is None or not self._yes_no_field(field) or field.kind == FieldKind.CHECKBOX:
            return self._decision(
                field,
                category,
                DecisionStatus.SENSITIVE,
                ValueSource.NONE,
                None,
                "Work authorization — not a plain yes/no question or not stated in your profile "
                f"for {country or 'this country'}; answer manually",
            )
        return self._fit_to_options(
            field,
            category,
            "Yes",
            DecisionStatus.FILLED,
            ValueSource.PROFILE,
            f"Profile: authorized to work in {country}",
        )

    def _sponsorship(self, field: FormField, category: QuestionCategory) -> FieldDecision:
        needs = self.profile.work_authorization.requires_sponsorship
        label = normalize_text(field.label)
        inverted = bool(re.search(r"\bwithout\b|\bnot require\b|\bno sponsorship\b", label))
        if needs is None or not self._yes_no_field(field) or field.kind == FieldKind.CHECKBOX:
            return self._decision(
                field,
                category,
                DecisionStatus.SENSITIVE,
                ValueSource.NONE,
                None,
                "Sponsorship — not stated in your profile or question is ambiguous; answer "
                "manually",
            )
        answer_yes = (not needs) if inverted else needs
        return self._fit_to_options(
            field,
            category,
            "Yes" if answer_yes else "No",
            DecisionStatus.FILLED,
            ValueSource.PROFILE,
            f"Profile: requires_sponsorship={str(needs).lower()}"
            + (" (question phrased 'without sponsorship')" if inverted else ""),
        )

    # profile -----------------------------------------------------------------
    def _profile_value(self, category: QuestionCategory) -> object:
        p = self.profile
        latest_edu = p.education[-1] if p.education else None
        current = p.current_job or (p.work_history[0] if p.work_history else None)
        loc_parts = [x for x in (p.location.city, p.location.state) if x]
        getters: dict[QuestionCategory, Callable[[], object]] = {
            Q.FULL_NAME: lambda: p.full_name,
            Q.FIRST_NAME: lambda: p.legal_first_name,
            Q.LAST_NAME: lambda: p.last_name,
            Q.PREFERRED_NAME: lambda: p.preferred_first_name,
            Q.EMAIL: lambda: str(p.email) if p.email else None,
            Q.PHONE: lambda: p.phone,
            Q.LOCATION: lambda: ", ".join(loc_parts) if loc_parts else None,
            Q.CITY: lambda: p.location.city,
            Q.STATE: lambda: p.location.state,
            Q.COUNTRY: lambda: p.location.country,
            Q.ADDRESS: lambda: None,
            Q.POSTAL_CODE: lambda: None,
            Q.LINKEDIN: lambda: str(p.links.linkedin) if p.links.linkedin else None,
            Q.GITHUB: lambda: str(p.links.github) if p.links.github else None,
            Q.PORTFOLIO: lambda: str(p.links.portfolio) if p.links.portfolio else None,
            Q.WEBSITE: lambda: str(p.links.portfolio) if p.links.portfolio else None,
            Q.CURRENT_COMPANY: lambda: current.company if current else None,
            Q.CURRENT_TITLE: lambda: current.title if current else None,
            Q.SCHOOL: lambda: latest_edu.institution if latest_edu else None,
            Q.DEGREE: lambda: latest_edu.degree if latest_edu else None,
            Q.DISCIPLINE: lambda: latest_edu.field_of_study if latest_edu else None,
            Q.YEARS_EXPERIENCE: lambda: (
                f"{p.years_of_experience:g}" if p.years_of_experience is not None else None
            ),
        }
        # Screening facts the user stored explicitly in the profile.
        if category == Q.START_DATE and p.preferences.earliest_start_date:
            return p.preferences.earliest_start_date.isoformat()
        if category == Q.RELOCATION and p.preferences.willing_to_relocate is not None:
            return "Yes" if p.preferences.willing_to_relocate else "No"
        getter = getters.get(category)
        return getter() if getter else _NOT_PROFILE

    def _from_profile(
        self, field: FormField, category: QuestionCategory, value: object
    ) -> FieldDecision:
        if value is None:
            remembered = self.memory.lookup(field.label, category)
            if remembered is not None:
                return self._from_memory(field, category, remembered)
            return self._unanswered(
                field, category, f"'{category.value}' is not set in your profile"
            )
        if category == Q.CURRENT_COMPANY and self.profile.current_job is None:
            return self._decision(
                field,
                category,
                DecisionStatus.NEEDS_REVIEW,
                ValueSource.PROFILE,
                None,
                "No current position in profile; check what the form expects",
            )
        return self._fit_to_options(
            field,
            category,
            str(value),
            DecisionStatus.FILLED,
            ValueSource.PROFILE,
            f"Profile: {category.value}",
        )

    # memory / llm -------------------------------------------------------------
    def _from_memory(
        self, field: FormField, category: QuestionCategory, remembered: RememberedAnswer
    ) -> FieldDecision:
        if remembered.policy == AnswerPolicy.NEVER_AUTOFILL:
            return self._decision(
                field,
                category,
                DecisionStatus.NEEDS_REVIEW,
                ValueSource.ANSWER_MEMORY,
                None,
                "Marked NEVER_AUTOFILL — answer manually",
                remembered.id,
            )
        status = (
            DecisionStatus.FILLED
            if remembered.policy == AnswerPolicy.AUTO_APPROVED
            else DecisionStatus.DRAFT
        )
        return self._fit_to_options(
            field,
            category,
            remembered.answer,
            status,
            ValueSource.ANSWER_MEMORY,
            f"Answer memory ({remembered.match} match, {remembered.policy.value})",
            remembered.id,
        )

    def _llm_draft(self, field: FormField, category: QuestionCategory) -> FieldDecision:
        assert self.llm is not None and self.grounding is not None
        options = field.options if field.kind in _CHOICE_KINDS else None
        try:
            draft = self.llm.draft_screening_answer(self.grounding, field.label, options)
        except LLMError as exc:
            log.warning("llm_draft_failed", label=field.label, error=str(exc))
            return self._unanswered(field, category, f"LLM draft failed: {exc}")
        if draft.requires_user_input or draft.text is None:
            return self._decision(
                field,
                category,
                DecisionStatus.NEEDS_REVIEW,
                ValueSource.LLM_DRAFT,
                None,
                f"REQUIRES_USER_INPUT — {draft.reason}",
            )
        reason = "LLM draft — review carefully"
        if draft.warnings:
            reason += "; " + "; ".join(draft.warnings)
        return self._fit_to_options(
            field, category, draft.text, DecisionStatus.DRAFT, ValueSource.LLM_DRAFT, reason
        )


_NOT_PROFILE = object()
