"""Greenhouse public Job Board API adapter.

Uses the documented, unauthenticated endpoints at ``boards-api.greenhouse.io``.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs, urlsplit

from job_assistant.errors import IngestionError
from job_assistant.ingestion.base import BoardJobSource, UrlJobSource
from job_assistant.models.enums import JobSource
from job_assistant.models.job import RawJobPosting
from job_assistant.utils.text import html_to_text

API = "https://boards-api.greenhouse.io/v1/boards"
_HOSTED = re.compile(
    r"^https?://(?:job-boards|boards)(?:\.eu)?\.greenhouse\.io/(?P<board>[\w-]+)/jobs/(?P<id>\d+)",
    re.IGNORECASE,
)
EMBED_BOARD = re.compile(r"greenhouse\.io/embed/job_(?:board|app)(?:/js)?\?for=([\w-]+)", re.I)


def parse_greenhouse_url(url: str) -> tuple[str, str] | None:
    """Return ``(board_token, job_id)`` for Greenhouse-hosted URLs."""
    match = _HOSTED.match(url.strip())
    if match:
        return match.group("board"), match.group("id")
    parts = urlsplit(url)
    if parts.netloc.endswith("greenhouse.io") and "embed/job_app" in parts.path:
        query = parse_qs(parts.query)
        if query.get("for") and query.get("token"):
            return query["for"][0], query["token"][0]
    return None


def hosted_application_url(board: str, job_id: str) -> str:
    return f"https://job-boards.greenhouse.io/{board}/jobs/{job_id}"


def posting_from_api(data: dict[str, Any], *, board: str, company: str) -> RawJobPosting:
    try:
        job_id = str(data["id"])
        title = data["title"]
    except KeyError as exc:
        raise IngestionError(f"Unexpected Greenhouse response: missing {exc}") from exc
    description = html_to_text(data.get("content") or "")
    location = (data.get("location") or {}).get("name")
    departments = data.get("departments") or []
    posted_at = None
    if data.get("updated_at"):
        try:
            posted_at = datetime.fromisoformat(data["updated_at"])
        except ValueError:
            posted_at = None
    return RawJobPosting(
        title=title,
        company=data.get("company_name") or company,
        description=description,
        location=location,
        posting_url=data.get("absolute_url") or hosted_application_url(board, job_id),
        application_url=hosted_application_url(board, job_id),
        source=JobSource.GREENHOUSE,
        external_id=f"{board}:{job_id}",
        department=departments[0].get("name") if departments else None,
        posted_at=posted_at,
    )


class _GreenhouseMixin:
    http: Any

    def company_name(self, board: str) -> str:
        try:
            info = self.http.get_json(f"{API}/{board}")
            name = info.get("name")
            if name:
                return str(name)
        except IngestionError:
            pass
        return board.replace("-", " ").title()


class GreenhouseSource(_GreenhouseMixin, UrlJobSource):
    name = "greenhouse"

    def can_handle(self, url: str) -> bool:
        return parse_greenhouse_url(url) is not None

    def fetch(self, url: str) -> RawJobPosting:
        parsed = parse_greenhouse_url(url)
        if parsed is None:
            raise IngestionError(f"Not a Greenhouse job URL: {url}")
        board, job_id = parsed
        return self.fetch_by_id(board, job_id)

    def fetch_by_id(self, board: str, job_id: str) -> RawJobPosting:
        data = self.http.get_json(f"{API}/{board}/jobs/{job_id}")
        return posting_from_api(data, board=board, company=self.company_name(board))


class GreenhouseBoard(_GreenhouseMixin, BoardJobSource):
    name = "greenhouse"

    def list_postings(self, board: str) -> list[RawJobPosting]:
        data = self.http.get_json(f"{API}/{board}/jobs", params={"content": "true"})
        company = self.company_name(board)
        return [posting_from_api(job, board=board, company=company) for job in data.get("jobs", [])]
