"""Ingestion orchestration: fetch -> dedup -> extract -> store."""

from __future__ import annotations

from dataclasses import dataclass

from job_assistant.database.base import Database
from job_assistant.database.repositories import JobRepository
from job_assistant.errors import IngestionError
from job_assistant.extraction.pipeline import build_requirements
from job_assistant.ingestion.dedup import find_duplicate
from job_assistant.ingestion.registry import board_source, source_for_url
from job_assistant.llm.service import LLMService
from job_assistant.models.enums import JobSource
from job_assistant.models.job import RawJobPosting
from job_assistant.utils.http import HttpClient
from job_assistant.utils.logging import get_logger
from job_assistant.utils.text import normalize_text

log = get_logger(__name__)


@dataclass(frozen=True)
class AddResult:
    job_id: int
    created: bool
    title: str
    company: str
    duplicate_reason: str | None = None


class IngestionService:
    def __init__(self, db: Database, http: HttpClient, llm: LLMService | None = None) -> None:
        self.db = db
        self.http = http
        self.llm = llm

    def store(self, raw: RawJobPosting) -> AddResult:
        """Store a posting unless it duplicates an existing one."""
        if len(raw.description.strip()) < 40:
            raise IngestionError(
                "The job description is empty or too short to evaluate.",
                hint="Paste the full posting text with `job paste`.",
            )
        with self.db.session() as session:
            repo = JobRepository(session)
            duplicate = find_duplicate(raw, repo)
            if duplicate is not None:
                log.info("job_duplicate", existing_id=duplicate.job_id, reason=duplicate.reason)
                return AddResult(duplicate.job_id, False, raw.title, raw.company, duplicate.reason)
            requirements = build_requirements(raw, self.llm)
            row = repo.add(raw, requirements)
            log.info(
                "job_added",
                job_id=row.id,
                source=raw.source,
                skills=len(requirements.required_skills),
            )
            return AddResult(row.id, True, raw.title, raw.company)

    def add_url(self, url: str, *, company_override: str | None = None) -> AddResult:
        source = source_for_url(url, self.http)
        log.info("job_fetch", source=source.name)
        raw = source.fetch(url)
        if company_override:
            raw = raw.model_copy(update={"company": company_override})
        return self.store(raw)

    def add_text(
        self,
        *,
        title: str,
        company: str,
        description: str,
        url: str | None = None,
        application_url: str | None = None,
        location: str | None = None,
    ) -> AddResult:
        raw = RawJobPosting(
            title=title,
            company=company,
            description=description,
            location=location,
            posting_url=url,
            application_url=application_url or url,
            source=JobSource.MANUAL,
        )
        return self.store(raw)

    def import_board(
        self,
        kind: str,
        board: str,
        *,
        title_keywords: list[str] | None = None,
        limit: int | None = None,
    ) -> list[AddResult]:
        """Import postings from a public board, optionally filtered by title keywords."""
        postings = board_source(kind, self.http).list_postings(board)
        keywords = [normalize_text(k) for k in title_keywords or [] if k.strip()]
        if keywords:
            postings = [p for p in postings if any(k in normalize_text(p.title) for k in keywords)]
        if limit:
            postings = postings[:limit]
        results: list[AddResult] = []
        for raw in postings:
            try:
                results.append(self.store(raw))
            except IngestionError as exc:
                log.warning("board_posting_skipped", title=raw.title, error=str(exc))
        return results
