"""Application workflow: duplicate checks -> materials -> autofill -> review -> record.

The browser is left open on the filled form while the user reviews; the assistant never
submits. The user tells us afterwards whether they submitted, and we record it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from job_assistant.answers.memory import AnswerMemory
from job_assistant.application.field_mapping import FieldMapper, MaterialPaths
from job_assistant.application.materials import CoverLetter, generate_cover_letter
from job_assistant.application.review import ReviewSummary
from job_assistant.application.state import SUBMITTED_STATUSES, transition
from job_assistant.browser.adapters.registry import adapter_for
from job_assistant.browser.session import BrowserSession
from job_assistant.browser.submission import SubmissionLock, looks_submitted
from job_assistant.config import Settings
from job_assistant.database.base import Database, utcnow
from job_assistant.database.repositories import (
    AnswerRepository,
    ApplicationRepository,
    JobRepository,
    ResumeRepository,
    job_to_record,
)
from job_assistant.database.tables import ApplicationAnswerRow
from job_assistant.errors import (
    DuplicateApplicationError,
    InvalidStatusTransitionError,
    JobAssistantError,
)
from job_assistant.llm.grounding import Grounding
from job_assistant.llm.service import LLMService
from job_assistant.matching.engine import MatchEngine
from job_assistant.models.enums import AnswerPolicy, JobStatus
from job_assistant.models.forms import FieldDecision
from job_assistant.models.profile import Profile
from job_assistant.utils.logging import get_logger

log = get_logger(__name__)


class UserVerdict(StrEnum):
    APPLIED = "applied"
    NOT_YET = "not_yet"
    SKIP = "skip"


class ReviewInteraction(Protocol):
    """How the service talks to the human (CLI implements this; tests fake it)."""

    def show_summary(self, summary: ReviewSummary) -> None: ...

    def wait_for_verdict(
        self, summary: ReviewSummary, submitted_probe: Callable[[], bool]
    ) -> UserVerdict: ...

    def choose_answers_to_save(
        self, drafts: list[FieldDecision]
    ) -> list[tuple[FieldDecision, AnswerPolicy]]: ...


@dataclass
class ApplyOptions:
    url_override: str | None = None
    cover_letter: bool = False
    use_llm: bool = True
    headless: bool | None = None
    persistent: bool | None = None
    allow_similar: bool = False


@dataclass
class ApplyResult:
    job_id: int
    verdict: UserVerdict
    summary: ReviewSummary


class ApplicationService:
    def __init__(
        self,
        settings: Settings,
        db: Database,
        profile: Profile,
        llm: LLMService | None = None,
        engine: MatchEngine | None = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self.profile = profile
        self.llm = llm
        self.engine = engine or MatchEngine()

    # --- duplicate prevention ---------------------------------------------------
    def check_can_apply(self, job_id: int, *, allow_similar: bool = False) -> None:
        with self.db.session() as session:
            jobs = JobRepository(session)
            job = jobs.get(job_id)
            if job.status in SUBMITTED_STATUSES:
                raise DuplicateApplicationError(
                    f"Job {job_id} is already '{job.status.value}' — not applying twice."
                )
            app = ApplicationRepository(session).for_job(job_id)
            if app is not None and app.applied_at is not None:
                raise DuplicateApplicationError(
                    f"Job {job_id} was applied to on {app.applied_at:%Y-%m-%d}."
                )
            if job.status == JobStatus.SKIPPED:
                raise InvalidStatusTransitionError(
                    f"Job {job_id} is marked skipped.",
                    hint=f"Run `job-assistant job status {job_id} reviewing` first.",
                )
            if not allow_similar:
                for other in jobs.by_company_and_title(job.company.name, job.title):
                    if other.id != job.id and other.status in SUBMITTED_STATUSES:
                        raise DuplicateApplicationError(
                            f"You already applied to '{other.title}' at {job.company.name} "
                            f"(job {other.id}).",
                            hint="Pass --allow-similar if this really is a different opening.",
                        )

    def mark_applied(self, job_id: int, note: str | None = None) -> None:
        with self.db.session() as session:
            jobs = JobRepository(session)
            job = jobs.get(job_id)
            if job.status in SUBMITTED_STATUSES:
                raise DuplicateApplicationError(f"Job {job_id} is already '{job.status.value}'.")
            transition(jobs, job, JobStatus.APPLIED, note or "marked applied by user")
            app = ApplicationRepository(session).get_or_create(job_id)
            app.applied_at = utcnow()
            if note:
                app.notes = "\n".join(filter(None, [app.notes, note]))

    # --- main workflow ------------------------------------------------------------
    def apply(
        self, job_id: int, options: ApplyOptions, interaction: ReviewInteraction
    ) -> ApplyResult:
        self.check_can_apply(job_id, allow_similar=options.allow_similar)
        with self.db.session() as session:
            row = JobRepository(session).get(job_id)
            record = job_to_record(row)
            resume = ResumeRepository(session).active()
            resume_info = (
                (
                    resume.id,
                    Path(resume.stored_path),
                    resume.text,
                    resume.structured.get("skills", []),
                    resume.version,
                )
                if resume
                else None
            )
            memory = AnswerMemory(AnswerRepository(session))
            if record.fit_score is None:
                match = self.engine.score(
                    self.profile, record, resume_info[3] if resume_info else []
                )
                JobRepository(session).set_score(row, match.score, match.model_dump())
                record = record.model_copy(update={"fit_score": match.score})

        url = options.url_override or record.application_url or record.posting_url
        if not url:
            raise JobAssistantError(
                f"Job {job_id} has no application URL.",
                hint="Pass --url with the application form URL.",
            )
        llm = (
            self.llm if (options.use_llm and self.llm is not None and self.llm.available) else None
        )
        grounding = Grounding(self.profile, resume_info[2] if resume_info else None, record)

        warnings: list[str] = []
        cover: CoverLetter | None = None
        if options.cover_letter:
            if llm is None:
                warnings.append("Cover letter requested but no LLM is configured — skipped.")
            else:
                cover = generate_cover_letter(
                    self.db, llm, grounding, self.settings.generated_dir / "cover_letters"
                )
                warnings.extend(cover.warnings)

        materials = MaterialPaths(
            resume=resume_info[1] if resume_info else None,
            cover_letter_file=cover.path if cover else None,
            cover_letter_text=cover.text if cover else None,
        )
        if resume_info is None:
            warnings.append("No resume imported — resume upload fields were left empty.")
        mapper = FieldMapper(self.profile, memory, materials, llm=llm, grounding=grounding)
        adapter = adapter_for(url, timeout_ms=self.settings.browser_timeout_ms)

        headless = self.settings.browser_headless if options.headless is None else options.headless
        persistent = (
            self.settings.browser_use_persistent_profile
            if options.persistent is None
            else options.persistent
        )
        with BrowserSession(
            headless=headless,
            persistent=persistent,
            profile_dir=self.settings.browser_profile_dir,
            slow_mo_ms=self.settings.browser_slow_mo_ms,
            timeout_ms=self.settings.browser_timeout_ms,
        ) as browser:
            page = browser.new_page()
            adapter.open(page, url)
            with SubmissionLock(page) as lock:
                fields = adapter.inspect_application(page)
                decisions = mapper.map_fields(fields)
                outcomes = adapter.fill_application(page, decisions)
                validation = adapter.validate_application(page, decisions)
            adapter.prepare_for_review(page, decisions, outcomes)

            summary = ReviewSummary(
                job_id=job_id,
                company=record.company,
                role=record.title,
                fit_score=record.fit_score,
                application_url=url,
                adapter=adapter.name,
                resume=(f"v{resume_info[4]} ({resume_info[1].name})" if resume_info else None),
                cover_letter=(
                    f"v{cover.version} ({cover.path.name}) — DRAFT, review it" if cover else None
                ),
                decisions=decisions,
                outcomes=outcomes,
                validation=validation,
                blocked_submit_attempts=lock.blocked_attempts,
                warnings=warnings,
            )
            self._record_prepared(
                job_id,
                summary,
                resume_info[0] if resume_info else None,
                cover.id if cover else None,
            )
            interaction.show_summary(summary)
            form_url = page.url
            verdict = interaction.wait_for_verdict(summary, lambda: looks_submitted(page, form_url))

        self._record_verdict(job_id, verdict)
        drafts = summary.llm_drafts()
        if drafts:
            self._save_answers(interaction.choose_answers_to_save(drafts))
        return ApplyResult(job_id, verdict, summary)

    # --- persistence --------------------------------------------------------------
    def _record_prepared(
        self,
        job_id: int,
        summary: ReviewSummary,
        resume_id: int | None,
        cover_letter_id: int | None,
    ) -> None:
        with self.db.session() as session:
            jobs = JobRepository(session)
            apps = ApplicationRepository(session)
            job = jobs.get(job_id)
            if job.status == JobStatus.READY_FOR_REVIEW:
                transition(jobs, job, JobStatus.PREPARED, "re-preparing application")
            transition(jobs, job, JobStatus.PREPARED, "autofill started")
            app = apps.get_or_create(job_id)
            app.application_url = summary.application_url
            app.adapter = summary.adapter
            app.resume_id = resume_id
            app.cover_letter_id = cover_letter_id
            app.prepared_at = utcnow()
            app.attempts = (app.attempts or 0) + 1
            failed = summary.failed_keys
            apps.replace_answers(
                app,
                [
                    ApplicationAnswerRow(
                        field_key=d.field.key[:300],
                        label=d.field.label,
                        category=d.category,
                        status="fill_failed" if d.field.key in failed else d.status.value,
                        source=d.source.value,
                        value=d.value,
                        saved_answer_id=d.saved_answer_id,
                    )
                    for d in summary.decisions
                ],
            )
            for d in summary.decisions:
                if d.saved_answer_id and d.will_fill and d.field.key not in failed:
                    AnswerRepository(session).mark_used(d.saved_answer_id)
            transition(jobs, job, JobStatus.READY_FOR_REVIEW, "form filled; awaiting review")

    def _record_verdict(self, job_id: int, verdict: UserVerdict) -> None:
        with self.db.session() as session:
            jobs = JobRepository(session)
            job = jobs.get(job_id)
            if verdict == UserVerdict.APPLIED:
                transition(jobs, job, JobStatus.APPLIED, "submitted by user")
                ApplicationRepository(session).get_or_create(job_id).applied_at = utcnow()
            elif verdict == UserVerdict.SKIP:
                transition(jobs, job, JobStatus.SKIPPED, "skipped after review")
        log.info("application_verdict", job_id=job_id, verdict=verdict.value)

    def _save_answers(self, chosen: list[tuple[FieldDecision, AnswerPolicy]]) -> None:
        if not chosen:
            return
        with self.db.session() as session:
            repo = AnswerRepository(session)
            for decision, policy in chosen:
                if decision.value:
                    repo.add(
                        question=decision.field.label,
                        answer=decision.value,
                        category=decision.category,
                        policy=policy,
                        source="llm_approved",
                    )
