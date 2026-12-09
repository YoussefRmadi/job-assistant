"""Application state transitions and duplicate-application prevention."""

from __future__ import annotations

import pytest

from job_assistant.application.service import ApplicationService
from job_assistant.application.state import TRANSITIONS, can_transition, transition
from job_assistant.config import Settings
from job_assistant.database.base import Database
from job_assistant.database.repositories import JobRepository
from job_assistant.errors import DuplicateApplicationError, InvalidStatusTransitionError
from job_assistant.models.enums import JobStatus
from job_assistant.models.job import JobRequirements, RawJobPosting
from job_assistant.models.profile import Profile

S = JobStatus


def _add_job(db: Database, title: str = "Backend Engineer", url: str = "https://a.com/1") -> int:
    with db.session() as session:
        row = JobRepository(session).add(
            RawJobPosting(title=title, company="Acme", description="x" * 50, posting_url=url),
            JobRequirements(),
        )
        return row.id


def test_every_status_has_transition_rules() -> None:
    assert set(TRANSITIONS) == set(JobStatus)


@pytest.mark.parametrize(
    ("current", "target", "ok"),
    [
        (S.DISCOVERED, S.REVIEWING, True),
        (S.DISCOVERED, S.READY_FOR_REVIEW, False),
        (S.PREPARED, S.READY_FOR_REVIEW, True),
        (S.READY_FOR_REVIEW, S.APPLIED, True),
        (S.APPLIED, S.INTERVIEWING, True),
        (S.APPLIED, S.PREPARED, False),
        (S.APPLIED, S.DISCOVERED, False),
        (S.INTERVIEWING, S.OFFER, True),
        (S.REJECTED, S.INTERVIEWING, False),
        (S.WITHDRAWN, S.APPLIED, False),
        (S.SKIPPED, S.REVIEWING, True),
    ],
)
def test_can_transition(current: JobStatus, target: JobStatus, ok: bool) -> None:
    assert can_transition(current, target) is ok


def test_transition_records_history(db: Database) -> None:
    job_id = _add_job(db)
    with db.session() as session:
        repo = JobRepository(session)
        row = repo.get(job_id)
        transition(repo, row, S.REVIEWING, "looking")
        transition(repo, row, S.PREPARED)
        with pytest.raises(InvalidStatusTransitionError):
            transition(repo, row, S.INTERVIEWING)
    with db.session() as session:
        row = JobRepository(session).get(job_id)
        assert row.status == S.PREPARED
        assert [e.to_status for e in row.status_events] == [S.DISCOVERED, S.REVIEWING, S.PREPARED]


def test_mark_applied_prevents_duplicates(db: Database, profile: Profile) -> None:
    job_id = _add_job(db)
    service = ApplicationService(Settings(), db, profile)
    service.mark_applied(job_id, "applied via referral")
    with pytest.raises(DuplicateApplicationError):
        service.mark_applied(job_id)
    with pytest.raises(DuplicateApplicationError):
        service.check_can_apply(job_id)


def test_similar_job_already_applied_blocks_unless_allowed(db: Database, profile: Profile) -> None:
    first = _add_job(db, url="https://a.com/1")
    second = _add_job(db, url="https://a.com/2")
    service = ApplicationService(Settings(), db, profile)
    service.mark_applied(first)
    with pytest.raises(DuplicateApplicationError) as info:
        service.check_can_apply(second)
    assert "--allow-similar" in (info.value.hint or "")
    service.check_can_apply(second, allow_similar=True)


def test_skipped_job_must_be_reopened(db: Database, profile: Profile) -> None:
    job_id = _add_job(db)
    with db.session() as session:
        repo = JobRepository(session)
        transition(repo, repo.get(job_id), S.SKIPPED)
    with pytest.raises(InvalidStatusTransitionError):
        ApplicationService(Settings(), db, profile).check_can_apply(job_id)
