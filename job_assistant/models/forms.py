"""Schemas describing application forms and the decisions made for each field."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field


class FieldKind(StrEnum):
    TEXT = "text"
    EMAIL = "email"
    TEL = "tel"
    URL = "url"
    NUMBER = "number"
    DATE = "date"
    TEXTAREA = "textarea"
    SELECT = "select"
    COMBOBOX = "combobox"  # custom (e.g. react-select) dropdown
    RADIO = "radio"
    CHECKBOX = "checkbox"  # single checkbox
    CHECKBOX_GROUP = "checkbox_group"
    FILE = "file"
    UNKNOWN = "unknown"


class FormField(BaseModel):
    """One logical question on an application form."""

    key: str  # stable key within this form (id, name or generated)
    label: str
    kind: FieldKind
    required: bool = False
    options: list[str] = Field(default_factory=list)
    element_id: str | None = None
    name: str | None = None
    placeholder: str | None = None
    section: str | None = None
    hint_category: str | None = None  # adapter-provided category (from known ids/names)
    current_value: str | None = None


class DecisionStatus(StrEnum):
    FILLED = "filled"  # confidently mapped from profile / approved answer
    DRAFT = "draft"  # filled with a draft that must be reviewed (LLM or review_required)
    NEEDS_REVIEW = "needs_review"  # not filled: ambiguous / unknown
    SENSITIVE = "sensitive"  # not filled: sensitive or legally significant
    SKIPPED = "skipped"  # intentionally left alone (optional & irrelevant)


class ValueSource(StrEnum):
    PROFILE = "profile"
    RESUME_FILE = "resume_file"
    COVER_LETTER_FILE = "cover_letter_file"
    ANSWER_MEMORY = "answer_memory"
    LLM_DRAFT = "llm_draft"
    NONE = "none"


class FieldDecision(BaseModel):
    field: FormField
    category: str
    status: DecisionStatus
    source: ValueSource = ValueSource.NONE
    value: str | None = None  # text value, chosen option label, or file path
    values: list[str] = Field(default_factory=list)  # for checkbox groups
    reason: str = ""
    saved_answer_id: int | None = None
    sensitive: bool = False

    @property
    def will_fill(self) -> bool:
        return self.status in (DecisionStatus.FILLED, DecisionStatus.DRAFT) and (
            self.value is not None or bool(self.values)
        )


class FillOutcome(BaseModel):
    key: str
    label: str
    success: bool
    strategy: str | None = None
    error: str | None = None


class ValidationIssue(BaseModel):
    key: str | None
    label: str
    problem: str


class ValidationReport(BaseModel):
    issues: list[ValidationIssue] = Field(default_factory=list)
    page_errors: list[str] = Field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.issues and not self.page_errors
