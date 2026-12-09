"""Job/application status state machine."""

from __future__ import annotations

from job_assistant.database.repositories import JobRepository
from job_assistant.database.tables import JobRow
from job_assistant.errors import InvalidStatusTransitionError
from job_assistant.models.enums import JobStatus

S = JobStatus

TRANSITIONS: dict[JobStatus, frozenset[JobStatus]] = {
    S.DISCOVERED: frozenset({S.REVIEWING, S.SKIPPED, S.PREPARED, S.APPLIED}),
    S.REVIEWING: frozenset({S.DISCOVERED, S.SKIPPED, S.PREPARED, S.APPLIED}),
    S.SKIPPED: frozenset({S.DISCOVERED, S.REVIEWING}),
    S.PREPARED: frozenset({S.READY_FOR_REVIEW, S.REVIEWING, S.SKIPPED, S.APPLIED, S.WITHDRAWN}),
    S.READY_FOR_REVIEW: frozenset({S.PREPARED, S.APPLIED, S.SKIPPED, S.WITHDRAWN}),
    S.APPLIED: frozenset({S.INTERVIEWING, S.REJECTED, S.OFFER, S.WITHDRAWN}),
    S.INTERVIEWING: frozenset({S.OFFER, S.REJECTED, S.WITHDRAWN}),
    S.OFFER: frozenset({S.WITHDRAWN}),
    S.REJECTED: frozenset(),
    S.WITHDRAWN: frozenset(),
}

# Statuses meaning "an application was actually sent" — used for duplicate prevention.
SUBMITTED_STATUSES: frozenset[JobStatus] = frozenset(
    {S.APPLIED, S.INTERVIEWING, S.REJECTED, S.OFFER, S.WITHDRAWN}
)


def can_transition(current: JobStatus, target: JobStatus) -> bool:
    return target in TRANSITIONS[current]


def transition(
    repo: JobRepository, job: JobRow, target: JobStatus, note: str | None = None
) -> None:
    """Change a job's status, recording the event. Raises on illegal transitions."""
    current = job.status
    if current == target:
        return
    if not can_transition(current, target):
        allowed = ", ".join(sorted(s.value for s in TRANSITIONS[current])) or "none (final)"
        raise InvalidStatusTransitionError(
            f"Cannot move job {job.id} from '{current.value}' to '{target.value}'. "
            f"Allowed: {allowed}."
        )
    job.status = target
    repo.add_status_event(job, current, target, note)
