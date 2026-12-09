"""Shared enumerations."""

from __future__ import annotations

from enum import StrEnum


class RemoteType(StrEnum):
    REMOTE = "remote"
    HYBRID = "hybrid"
    ONSITE = "onsite"
    UNKNOWN = "unknown"


class EmploymentType(StrEnum):
    FULL_TIME = "full_time"
    PART_TIME = "part_time"
    CONTRACT = "contract"
    INTERNSHIP = "internship"
    TEMPORARY = "temporary"
    UNKNOWN = "unknown"


class SalaryPeriod(StrEnum):
    YEAR = "year"
    HOUR = "hour"
    MONTH = "month"


class EducationLevel(StrEnum):
    NONE = "none"
    HIGH_SCHOOL = "high_school"
    ASSOCIATE = "associate"
    BACHELOR = "bachelor"
    MASTER = "master"
    DOCTORATE = "doctorate"

    @property
    def rank(self) -> int:
        return list(EducationLevel).index(self)


class JobStatus(StrEnum):
    DISCOVERED = "discovered"
    REVIEWING = "reviewing"
    SKIPPED = "skipped"
    PREPARED = "prepared"
    READY_FOR_REVIEW = "ready_for_review"
    APPLIED = "applied"
    INTERVIEWING = "interviewing"
    REJECTED = "rejected"
    OFFER = "offer"
    WITHDRAWN = "withdrawn"


class SkillImportance(StrEnum):
    REQUIRED = "required"
    PREFERRED = "preferred"


class AnswerPolicy(StrEnum):
    """How a stored screening answer may be used."""

    AUTO_APPROVED = "auto_approved"  # fill automatically (still shown in the review summary)
    REVIEW_REQUIRED = "review_required"  # fill as a draft and flag for review
    NEVER_AUTOFILL = "never_autofill"  # never fill; always ask


class JobSource(StrEnum):
    GREENHOUSE = "greenhouse"
    LEVER = "lever"
    WEB = "web"
    MANUAL = "manual"
