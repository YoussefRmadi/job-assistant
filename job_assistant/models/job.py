"""Job posting schemas used between ingestion, extraction, storage and matching."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from job_assistant.models.enums import (
    EducationLevel,
    EmploymentType,
    JobSource,
    JobStatus,
    RemoteType,
    SalaryPeriod,
)


class Salary(BaseModel):
    minimum: int | None = Field(default=None, ge=0)
    maximum: int | None = Field(default=None, ge=0)
    currency: str = "USD"
    period: SalaryPeriod = SalaryPeriod.YEAR

    def annualized(self) -> tuple[int | None, int | None]:
        factor = {SalaryPeriod.YEAR: 1, SalaryPeriod.MONTH: 12, SalaryPeriod.HOUR: 2080}[
            self.period
        ]
        lo = self.minimum * factor if self.minimum is not None else None
        hi = self.maximum * factor if self.maximum is not None else None
        return lo, hi

    def display(self) -> str:
        def fmt(v: int | None) -> str:
            return f"{v:,}" if v is not None else "?"

        return f"{self.currency} {fmt(self.minimum)}-{fmt(self.maximum)}/{self.period.value}"


class JobRequirements(BaseModel):
    """Structured requirements extracted from a posting description."""

    required_skills: list[str] = Field(default_factory=list)
    preferred_skills: list[str] = Field(default_factory=list)
    min_years_experience: float | None = None
    education_level: EducationLevel | None = None
    education_text: str | None = None
    remote_type: RemoteType = RemoteType.UNKNOWN
    employment_type: EmploymentType = EmploymentType.UNKNOWN
    salary: Salary | None = None
    industry: str | None = None
    extraction_method: str = "heuristic"


class RawJobPosting(BaseModel):
    """What an ingestion adapter returns, before extraction/dedup/storage."""

    title: str
    company: str
    description: str
    location: str | None = None
    posting_url: str | None = None
    application_url: str | None = None
    source: JobSource = JobSource.MANUAL
    external_id: str | None = None
    employment_type: EmploymentType | None = None
    remote_type: RemoteType | None = None
    salary: Salary | None = None
    department: str | None = None
    posted_at: datetime | None = None


class JobRecord(BaseModel):
    """A stored job, as read back from the database."""

    id: int
    title: str
    company: str
    location: str | None
    description: str
    posting_url: str | None
    application_url: str | None
    source: JobSource
    external_id: str | None
    status: JobStatus
    discovered_at: datetime
    requirements: JobRequirements
    fit_score: float | None = None
    fit_explanation: dict | None = None  # type: ignore[type-arg]
