"""End-to-end `apply` workflow against local fixtures (offline headless Chromium).

Kept separate from test_browser.py: ApplicationService starts its own Playwright instance,
which cannot run while another sync Playwright instance is active in the same thread.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from job_assistant.application.review import ReviewSummary
from job_assistant.application.service import ApplicationService, ApplyOptions, UserVerdict
from job_assistant.config import Settings
from job_assistant.database.base import Database
from job_assistant.database.repositories import ApplicationRepository, JobRepository
from job_assistant.errors import BrowserError, DuplicateApplicationError
from job_assistant.ingestion.service import IngestionService
from job_assistant.models.enums import JobStatus
from job_assistant.models.forms import FieldDecision
from job_assistant.models.profile import Profile
from job_assistant.resume.importer import import_resume
from job_assistant.utils.http import HttpClient
from tests.conftest import FIXTURES

pytestmark = pytest.mark.browser

GREENHOUSE = (FIXTURES / "greenhouse_form.html").as_uri()
LEVER = (FIXTURES / "lever_form.html").as_uri()


@pytest.fixture(autouse=True, scope="module")
def _require_chromium() -> None:
    from job_assistant.browser.session import BrowserSession

    try:
        BrowserSession(headless=True).__enter__().close()
    except BrowserError as exc:
        pytest.skip(f"Chromium not available: {exc}")


class FakeReview:
    def __init__(self, verdict: UserVerdict) -> None:
        self.verdict = verdict
        self.summary: ReviewSummary | None = None
        self.probe_result: bool | None = None

    def show_summary(self, summary: ReviewSummary) -> None:
        self.summary = summary

    def wait_for_verdict(
        self, summary: ReviewSummary, submitted_probe: Callable[[], bool]
    ) -> UserVerdict:
        self.probe_result = submitted_probe()
        return self.verdict

    def choose_answers_to_save(self, drafts: list[FieldDecision]) -> list:  # type: ignore[type-arg]
        return []


def test_apply_end_to_end_records_and_prevents_duplicates(
    tmp_path: Path, db: Database, profile: Profile
) -> None:
    settings = Settings(
        data_dir=tmp_path, browser_headless=True, browser_timeout_ms=4000, browser_slow_mo_ms=0
    )
    resume_txt = tmp_path / "resume.txt"
    resume_txt.write_text(
        "Test Person\nExperience\nAcme Corp — Software Engineer\nSkills\nPython, SQL\n",
        encoding="utf-8",
    )
    import_resume(resume_txt, db=db, resumes_dir=tmp_path / "resumes")
    added = IngestionService(db, HttpClient()).add_text(
        title="Software Engineer",
        company="Example Co",
        url="https://example.com/jobs/9",
        application_url=GREENHOUSE,
        description="Requirements:\n- Python\n- SQL\n2+ years of experience. Hybrid.",
    )

    service = ApplicationService(settings, db, profile)
    review = FakeReview(UserVerdict.APPLIED)
    result = service.apply(added.job_id, ApplyOptions(use_llm=False), review)

    assert review.summary is not None and review.probe_result is False
    summary = review.summary
    assert summary.adapter == "generic"
    assert {d.field.key for d in summary.auto_filled()} >= {"first_name", "email", "resume"}
    assert {d.field.key for d in summary.needs_review()} >= {"question_105", "privacy"}
    assert result.verdict == UserVerdict.APPLIED
    with db.session() as s:
        job = JobRepository(s).get(added.job_id)
        assert job.status == JobStatus.APPLIED
        app = ApplicationRepository(s).for_job(added.job_id)
        assert app is not None and app.applied_at is not None and app.resume_id is not None
        assert any(a.field_key == "first_name" and a.value == "Test" for a in app.answers)
        statuses = [e.to_status for e in job.status_events]
        assert statuses[-3:] == [JobStatus.PREPARED, JobStatus.READY_FOR_REVIEW, JobStatus.APPLIED]
    with pytest.raises(DuplicateApplicationError):
        service.apply(added.job_id, ApplyOptions(use_llm=False), FakeReview(UserVerdict.APPLIED))


def test_apply_not_yet_keeps_ready_for_review_and_can_rerun(
    tmp_path: Path, db: Database, profile: Profile
) -> None:
    settings = Settings(
        data_dir=tmp_path, browser_headless=True, browser_timeout_ms=4000, browser_slow_mo_ms=0
    )
    added = IngestionService(db, HttpClient()).add_text(
        title="Backend Engineer",
        company="Lever Co",
        application_url=LEVER,
        description="Requirements: Python and PostgreSQL. Full-time, on-site in Chicago.",
    )
    service = ApplicationService(settings, db, profile)
    service.apply(added.job_id, ApplyOptions(use_llm=False), FakeReview(UserVerdict.NOT_YET))
    service.apply(added.job_id, ApplyOptions(use_llm=False), FakeReview(UserVerdict.NOT_YET))
    with db.session() as s:
        assert JobRepository(s).get(added.job_id).status == JobStatus.READY_FOR_REVIEW
        app = ApplicationRepository(s).for_job(added.job_id)
        assert app is not None and app.attempts == 2 and app.applied_at is None
