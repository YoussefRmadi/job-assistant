"""Duplicate-job detection.

A candidate is a duplicate of a stored job if any of these hold (checked in order):

1. same canonical posting URL or application URL
2. same source + external id (e.g. ``greenhouse:acme:123``)
3. identical normalized description (content hash)
4. same normalized company + title *and* near-identical description (shingle Jaccard)

Same company/title with materially different content (e.g. another location) is kept.
"""

from __future__ import annotations

from dataclasses import dataclass

from job_assistant.database.repositories import JobRepository
from job_assistant.models.job import RawJobPosting
from job_assistant.utils.text import content_hash, jaccard, shingles

SIMILARITY_THRESHOLD = 0.85


@dataclass(frozen=True)
class DuplicateMatch:
    job_id: int
    reason: str


def description_similarity(a: str, b: str) -> float:
    return jaccard(shingles(a), shingles(b))


def find_duplicate(candidate: RawJobPosting, repo: JobRepository) -> DuplicateMatch | None:
    for url in (candidate.posting_url, candidate.application_url):
        if not url:
            continue
        row = repo.by_canonical_url(url) or repo.by_application_url(url)
        if row is not None:
            return DuplicateMatch(row.id, "same URL")

    if candidate.external_id:
        row = repo.by_external_id(candidate.source, candidate.external_id)
        if row is not None:
            return DuplicateMatch(row.id, f"same {candidate.source} posting id")

    row = repo.by_content_hash(content_hash(candidate.description))
    if row is not None:
        return DuplicateMatch(row.id, "identical description")

    for row in repo.by_company_and_title(candidate.company, candidate.title):
        same_location = (row.location or "").strip().lower() == (
            candidate.location or ""
        ).strip().lower()
        similarity = description_similarity(row.description, candidate.description)
        if similarity >= SIMILARITY_THRESHOLD and (same_location or similarity >= 0.97):
            return DuplicateMatch(row.id, f"same company/title, {similarity:.0%} similar text")
    return None
