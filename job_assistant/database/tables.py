"""Normalized ORM schema.

companies 1─* jobs *─* skills (via job_skills, with importance)
jobs 1─1 applications 1─* application_answers
jobs 1─* status_events, jobs 1─* cover_letters
resumes (versioned originals), saved_answers (answer memory)
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from job_assistant.database.base import Base, utcnow
from job_assistant.models.enums import (
    AnswerPolicy,
    EducationLevel,
    EmploymentType,
    JobSource,
    JobStatus,
    RemoteType,
    SalaryPeriod,
    SkillImportance,
)


def _enum(enum_cls: type) -> Enum:
    return Enum(
        enum_cls, values_callable=lambda e: [m.value for m in e], native_enum=False, length=32
    )


class CompanyRow(Base):
    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(300))
    normalized_name: Mapped[str] = mapped_column(String(300), unique=True, index=True)

    jobs: Mapped[list[JobRow]] = relationship(back_populates="company")


class SkillRow(Base):
    __tablename__ = "skills"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True, index=True)


class JobSkillRow(Base):
    __tablename__ = "job_skills"

    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True)
    skill_id: Mapped[int] = mapped_column(ForeignKey("skills.id"), primary_key=True)
    importance: Mapped[SkillImportance] = mapped_column(_enum(SkillImportance))

    skill: Mapped[SkillRow] = relationship(lazy="joined")


class JobRow(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint("source", "external_id", name="uq_jobs_source_external"),
        Index("ix_jobs_company_title", "company_id", "normalized_title"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"))
    title: Mapped[str] = mapped_column(String(300))
    normalized_title: Mapped[str] = mapped_column(String(300))
    location: Mapped[str | None] = mapped_column(String(300))
    remote_type: Mapped[RemoteType] = mapped_column(_enum(RemoteType), default=RemoteType.UNKNOWN)
    employment_type: Mapped[EmploymentType] = mapped_column(
        _enum(EmploymentType), default=EmploymentType.UNKNOWN
    )
    salary_min: Mapped[int | None] = mapped_column(Integer)
    salary_max: Mapped[int | None] = mapped_column(Integer)
    salary_currency: Mapped[str | None] = mapped_column(String(8))
    salary_period: Mapped[SalaryPeriod | None] = mapped_column(_enum(SalaryPeriod))
    posting_url: Mapped[str | None] = mapped_column(Text)
    canonical_url: Mapped[str | None] = mapped_column(Text, unique=True)
    application_url: Mapped[str | None] = mapped_column(Text)
    source: Mapped[JobSource] = mapped_column(_enum(JobSource))
    external_id: Mapped[str | None] = mapped_column(String(200))
    department: Mapped[str | None] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    min_years_experience: Mapped[float | None] = mapped_column(Float)
    education_level: Mapped[EducationLevel | None] = mapped_column(_enum(EducationLevel))
    education_text: Mapped[str | None] = mapped_column(Text)
    industry: Mapped[str | None] = mapped_column(String(200))
    extraction_method: Mapped[str] = mapped_column(String(32), default="heuristic")
    status: Mapped[JobStatus] = mapped_column(
        _enum(JobStatus), default=JobStatus.DISCOVERED, index=True
    )
    discovered_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    fit_score: Mapped[float | None] = mapped_column(Float, index=True)
    fit_explanation: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    scored_at: Mapped[datetime | None] = mapped_column(DateTime)

    company: Mapped[CompanyRow] = relationship(back_populates="jobs", lazy="joined")
    skills: Mapped[list[JobSkillRow]] = relationship(cascade="all, delete-orphan", lazy="selectin")
    application: Mapped[ApplicationRow | None] = relationship(back_populates="job", uselist=False)
    status_events: Mapped[list[StatusEventRow]] = relationship(
        cascade="all, delete-orphan", order_by="StatusEventRow.id"
    )


class StatusEventRow(Base):
    __tablename__ = "status_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    from_status: Mapped[JobStatus | None] = mapped_column(_enum(JobStatus))
    to_status: Mapped[JobStatus] = mapped_column(_enum(JobStatus))
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    note: Mapped[str | None] = mapped_column(Text)


class ResumeRow(Base):
    __tablename__ = "resumes"

    id: Mapped[int] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(Integer, unique=True)
    label: Mapped[str | None] = mapped_column(String(200))
    original_filename: Mapped[str] = mapped_column(String(300))
    stored_path: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    text: Mapped[str] = mapped_column(Text)
    structured: Mapped[dict[str, Any]] = mapped_column(JSON)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    imported_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class CoverLetterRow(Base):
    __tablename__ = "cover_letters"
    __table_args__ = (UniqueConstraint("job_id", "version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    file_path: Mapped[str | None] = mapped_column(Text)
    approved: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ApplicationRow(Base):
    __tablename__ = "applications"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), unique=True)
    application_url: Mapped[str | None] = mapped_column(Text)
    adapter: Mapped[str | None] = mapped_column(String(50))
    resume_id: Mapped[int | None] = mapped_column(ForeignKey("resumes.id"))
    cover_letter_id: Mapped[int | None] = mapped_column(ForeignKey("cover_letters.id"))
    prepared_at: Mapped[datetime | None] = mapped_column(DateTime)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime)
    notes: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)

    job: Mapped[JobRow] = relationship(back_populates="application", lazy="joined")
    resume: Mapped[ResumeRow | None] = relationship(lazy="joined")
    cover_letter: Mapped[CoverLetterRow | None] = relationship(lazy="joined")
    answers: Mapped[list[ApplicationAnswerRow]] = relationship(
        cascade="all, delete-orphan", lazy="selectin", order_by="ApplicationAnswerRow.id"
    )


class ApplicationAnswerRow(Base):
    __tablename__ = "application_answers"

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE"), index=True
    )
    field_key: Mapped[str] = mapped_column(String(300))
    label: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32))
    source: Mapped[str] = mapped_column(String(32))
    value: Mapped[str | None] = mapped_column(Text)
    saved_answer_id: Mapped[int | None] = mapped_column(
        ForeignKey("saved_answers.id", ondelete="SET NULL")
    )


class SavedAnswerRow(Base):
    """Reusable answer memory for screening questions."""

    __tablename__ = "saved_answers"

    id: Mapped[int] = mapped_column(primary_key=True)
    question: Mapped[str] = mapped_column(Text)
    normalized_question: Mapped[str] = mapped_column(Text, index=True)
    category: Mapped[str] = mapped_column(String(64), index=True)
    answer: Mapped[str] = mapped_column(Text)
    policy: Mapped[AnswerPolicy] = mapped_column(_enum(AnswerPolicy))
    reuse_for_category: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str] = mapped_column(String(32), default="user")
    times_used: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
