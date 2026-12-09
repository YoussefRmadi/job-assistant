"""Repositories: the only code that issues queries against the ORM tables."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from job_assistant.database.base import utcnow
from job_assistant.database.tables import (
    ApplicationAnswerRow,
    ApplicationRow,
    CompanyRow,
    CoverLetterRow,
    JobRow,
    JobSkillRow,
    ResumeRow,
    SavedAnswerRow,
    SkillRow,
    StatusEventRow,
)
from job_assistant.errors import NotFoundError
from job_assistant.models.enums import AnswerPolicy, JobStatus, SkillImportance
from job_assistant.models.job import JobRecord, JobRequirements, RawJobPosting, Salary
from job_assistant.utils.text import (
    canonicalize_url,
    content_hash,
    normalize_company,
    normalize_text,
    normalize_title,
)


class JobRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    # --- companies / skills ---------------------------------------------------
    def get_or_create_company(self, name: str) -> CompanyRow:
        key = normalize_company(name) or normalize_text(name)
        row = self.session.scalar(select(CompanyRow).where(CompanyRow.normalized_name == key))
        if row is None:
            row = CompanyRow(name=name.strip(), normalized_name=key)
            self.session.add(row)
            self.session.flush()
        return row

    def _get_or_create_skill(self, name: str) -> SkillRow:
        key = name.strip().lower()
        row = self.session.scalar(select(SkillRow).where(SkillRow.name == key))
        if row is None:
            row = SkillRow(name=key)
            self.session.add(row)
            self.session.flush()
        return row

    # --- create / update ------------------------------------------------------
    def add(self, raw: RawJobPosting, requirements: JobRequirements) -> JobRow:
        company = self.get_or_create_company(raw.company)
        salary = requirements.salary or raw.salary
        row = JobRow(
            company_id=company.id,
            title=raw.title.strip(),
            normalized_title=normalize_title(raw.title),
            location=raw.location,
            posting_url=raw.posting_url,
            canonical_url=canonicalize_url(raw.posting_url) if raw.posting_url else None,
            application_url=raw.application_url or raw.posting_url,
            source=raw.source,
            external_id=raw.external_id,
            department=raw.department,
            description=raw.description,
            content_hash=content_hash(raw.description),
            status=JobStatus.DISCOVERED,
        )
        self.session.add(row)
        self.session.flush()
        self.set_requirements(row, requirements, salary=salary)
        self.session.add(
            StatusEventRow(
                job_id=row.id, from_status=None, to_status=JobStatus.DISCOVERED, note="discovered"
            )
        )
        return row

    def set_requirements(
        self, row: JobRow, req: JobRequirements, *, salary: Salary | None = None
    ) -> None:
        row.remote_type = req.remote_type
        row.employment_type = req.employment_type
        row.min_years_experience = req.min_years_experience
        row.education_level = req.education_level
        row.education_text = req.education_text
        row.industry = req.industry
        row.extraction_method = req.extraction_method
        salary = salary or req.salary
        if salary is not None:
            row.salary_min, row.salary_max = salary.minimum, salary.maximum
            row.salary_currency, row.salary_period = salary.currency, salary.period
        row.skills.clear()
        self.session.flush()
        seen: set[str] = set()
        for importance, names in (
            (SkillImportance.REQUIRED, req.required_skills),
            (SkillImportance.PREFERRED, req.preferred_skills),
        ):
            for name in names:
                skill = self._get_or_create_skill(name)
                if skill.name in seen:
                    continue
                seen.add(skill.name)
                row.skills.append(JobSkillRow(skill_id=skill.id, importance=importance))
        self.session.flush()

    def set_score(self, row: JobRow, score: int, explanation: dict[str, Any]) -> None:
        row.fit_score = score
        row.fit_explanation = explanation
        row.scored_at = utcnow()

    # --- lookups --------------------------------------------------------------
    def get(self, job_id: int) -> JobRow:
        row = self.session.get(JobRow, job_id)
        if row is None:
            raise NotFoundError(f"No job with id {job_id}", hint="Run `job-assistant job list`.")
        return row

    def by_canonical_url(self, url: str) -> JobRow | None:
        return self.session.scalar(
            select(JobRow).where(JobRow.canonical_url == canonicalize_url(url))
        )

    def by_application_url(self, url: str) -> JobRow | None:
        canon = canonicalize_url(url)
        for row in self.session.scalars(select(JobRow).where(JobRow.application_url.is_not(None))):
            if row.application_url and canonicalize_url(row.application_url) == canon:
                return row
        return None

    def by_external_id(self, source: str, external_id: str) -> JobRow | None:
        return self.session.scalar(
            select(JobRow).where(JobRow.source == source, JobRow.external_id == external_id)
        )

    def by_content_hash(self, digest: str) -> JobRow | None:
        return self.session.scalar(select(JobRow).where(JobRow.content_hash == digest).limit(1))

    def by_company_and_title(self, company: str, title: str) -> Sequence[JobRow]:
        key = normalize_company(company) or normalize_text(company)
        return self.session.scalars(
            select(JobRow)
            .join(CompanyRow)
            .where(
                CompanyRow.normalized_name == key, JobRow.normalized_title == normalize_title(title)
            )
        ).all()

    def list(
        self,
        *,
        statuses: Sequence[JobStatus] | None = None,
        min_score: float | None = None,
        order_by_score: bool = False,
        limit: int | None = None,
    ) -> Sequence[JobRow]:
        stmt = select(JobRow)
        if statuses:
            stmt = stmt.where(JobRow.status.in_(list(statuses)))
        if min_score is not None:
            stmt = stmt.where(JobRow.fit_score >= min_score)
        if order_by_score:
            stmt = stmt.order_by(JobRow.fit_score.is_(None), JobRow.fit_score.desc(), JobRow.id)
        else:
            stmt = stmt.order_by(JobRow.id)
        if limit:
            stmt = stmt.limit(limit)
        return self.session.scalars(stmt).unique().all()

    def add_status_event(
        self, row: JobRow, old: JobStatus | None, new: JobStatus, note: str | None
    ) -> None:
        self.session.add(StatusEventRow(job_id=row.id, from_status=old, to_status=new, note=note))


def requirements_from_row(row: JobRow) -> JobRequirements:
    salary = None
    if row.salary_min is not None or row.salary_max is not None:
        salary = Salary(
            minimum=row.salary_min,
            maximum=row.salary_max,
            currency=row.salary_currency or "USD",
            period=row.salary_period or "year",
        )
    return JobRequirements(
        required_skills=[
            s.skill.name for s in row.skills if s.importance == SkillImportance.REQUIRED
        ],
        preferred_skills=[
            s.skill.name for s in row.skills if s.importance == SkillImportance.PREFERRED
        ],
        min_years_experience=row.min_years_experience,
        education_level=row.education_level,
        education_text=row.education_text,
        remote_type=row.remote_type,
        employment_type=row.employment_type,
        salary=salary,
        industry=row.industry,
        extraction_method=row.extraction_method,
    )


def job_to_record(row: JobRow) -> JobRecord:
    return JobRecord(
        id=row.id,
        title=row.title,
        company=row.company.name,
        location=row.location,
        description=row.description,
        posting_url=row.posting_url,
        application_url=row.application_url,
        source=row.source,
        external_id=row.external_id,
        status=row.status,
        discovered_at=row.discovered_at,
        requirements=requirements_from_row(row),
        fit_score=row.fit_score,
        fit_explanation=row.fit_explanation,
    )


class ResumeRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def by_sha(self, sha: str) -> ResumeRow | None:
        return self.session.scalar(select(ResumeRow).where(ResumeRow.sha256 == sha))

    def next_version(self) -> int:
        current = self.session.scalar(select(func.max(ResumeRow.version)))
        return (current or 0) + 1

    def add(self, row: ResumeRow, *, make_active: bool = True) -> ResumeRow:
        if make_active:
            for other in self.session.scalars(select(ResumeRow).where(ResumeRow.is_active)):
                other.is_active = False
            row.is_active = True
        self.session.add(row)
        self.session.flush()
        return row

    def active(self) -> ResumeRow | None:
        return self.session.scalar(select(ResumeRow).where(ResumeRow.is_active))

    def list(self) -> Sequence[ResumeRow]:
        return self.session.scalars(select(ResumeRow).order_by(ResumeRow.version)).all()

    def get(self, resume_id: int) -> ResumeRow:
        row = self.session.get(ResumeRow, resume_id)
        if row is None:
            raise NotFoundError(f"No resume with id {resume_id}")
        return row

    def activate(self, resume_id: int) -> ResumeRow:
        target = self.get(resume_id)
        for other in self.session.scalars(select(ResumeRow).where(ResumeRow.is_active)):
            other.is_active = False
        target.is_active = True
        return target


class AnswerRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add(
        self,
        *,
        question: str,
        answer: str,
        category: str,
        policy: AnswerPolicy,
        reuse_for_category: bool = False,
        source: str = "user",
    ) -> SavedAnswerRow:
        normalized = normalize_text(question)
        existing = self.session.scalar(
            select(SavedAnswerRow).where(SavedAnswerRow.normalized_question == normalized)
        )
        if existing is not None:
            existing.answer = answer
            existing.category = category
            existing.policy = policy
            existing.reuse_for_category = reuse_for_category
            existing.source = source
            self.session.flush()
            return existing
        row = SavedAnswerRow(
            question=question.strip(),
            normalized_question=normalized,
            category=category,
            answer=answer,
            policy=policy,
            reuse_for_category=reuse_for_category,
            source=source,
        )
        self.session.add(row)
        self.session.flush()
        return row

    def get(self, answer_id: int) -> SavedAnswerRow:
        row = self.session.get(SavedAnswerRow, answer_id)
        if row is None:
            raise NotFoundError(f"No saved answer with id {answer_id}")
        return row

    def list(self, category: str | None = None) -> Sequence[SavedAnswerRow]:
        stmt = select(SavedAnswerRow).order_by(SavedAnswerRow.category, SavedAnswerRow.id)
        if category:
            stmt = stmt.where(SavedAnswerRow.category == category)
        return self.session.scalars(stmt).all()

    def delete(self, answer_id: int) -> None:
        self.session.delete(self.get(answer_id))

    def mark_used(self, answer_id: int) -> None:
        row = self.session.get(SavedAnswerRow, answer_id)
        if row is not None:
            row.times_used += 1


class ApplicationRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def for_job(self, job_id: int) -> ApplicationRow | None:
        return self.session.scalar(select(ApplicationRow).where(ApplicationRow.job_id == job_id))

    def get_or_create(self, job_id: int) -> ApplicationRow:
        row = self.for_job(job_id)
        if row is None:
            row = ApplicationRow(job_id=job_id)
            self.session.add(row)
            self.session.flush()
        return row

    def replace_answers(self, app: ApplicationRow, answers: list[ApplicationAnswerRow]) -> None:
        app.answers.clear()
        self.session.flush()
        app.answers.extend(answers)
        self.session.flush()

    def list(self, statuses: Sequence[JobStatus] | None = None) -> Sequence[ApplicationRow]:
        stmt = select(ApplicationRow).join(JobRow).order_by(ApplicationRow.id)
        if statuses:
            stmt = stmt.where(JobRow.status.in_(list(statuses)))
        return self.session.scalars(stmt).unique().all()

    def next_cover_letter_version(self, job_id: int) -> int:
        current = self.session.scalar(
            select(func.max(CoverLetterRow.version)).where(CoverLetterRow.job_id == job_id)
        )
        return (current or 0) + 1

    def add_cover_letter(self, row: CoverLetterRow) -> CoverLetterRow:
        self.session.add(row)
        self.session.flush()
        return row
