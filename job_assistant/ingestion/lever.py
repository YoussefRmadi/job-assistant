"""Lever public Postings API adapter (``api.lever.co/v0/postings``)."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from job_assistant.errors import IngestionError
from job_assistant.ingestion.base import BoardJobSource, UrlJobSource
from job_assistant.models.enums import EmploymentType, JobSource, RemoteType, SalaryPeriod
from job_assistant.models.job import RawJobPosting, Salary
from job_assistant.utils.text import html_to_text

_HOSTED = re.compile(
    r"^https?://jobs\.(?P<eu>eu\.)?lever\.co/(?P<company>[\w.-]+)/(?P<id>[0-9a-f-]{36})",
    re.IGNORECASE,
)
_WORKPLACE = {
    "remote": RemoteType.REMOTE,
    "hybrid": RemoteType.HYBRID,
    "onsite": RemoteType.ONSITE,
    "on-site": RemoteType.ONSITE,
}
_INTERVAL = {
    "per-year-salary": SalaryPeriod.YEAR,
    "per-hour-wage": SalaryPeriod.HOUR,
    "per-month-salary": SalaryPeriod.MONTH,
}


def parse_lever_url(url: str) -> tuple[str, str, bool] | None:
    """Return ``(company_slug, posting_id, is_eu)`` for Lever-hosted URLs."""
    match = _HOSTED.match(url.strip())
    if not match:
        return None
    return match.group("company"), match.group("id"), bool(match.group("eu"))


def _api_base(eu: bool) -> str:
    return "https://api.eu.lever.co/v0/postings" if eu else "https://api.lever.co/v0/postings"


def _employment_type(commitment: str | None) -> EmploymentType | None:
    if not commitment:
        return None
    c = commitment.lower()
    if "intern" in c:
        return EmploymentType.INTERNSHIP
    if "contract" in c:
        return EmploymentType.CONTRACT
    if "part" in c:
        return EmploymentType.PART_TIME
    if "full" in c:
        return EmploymentType.FULL_TIME
    if "temp" in c:
        return EmploymentType.TEMPORARY
    return None


def posting_from_api(data: dict[str, Any], *, company: str) -> RawJobPosting:
    try:
        posting_id = data["id"]
        title = data["text"]
    except KeyError as exc:
        raise IngestionError(f"Unexpected Lever response: missing {exc}") from exc
    parts = [data.get("descriptionPlain") or html_to_text(data.get("description") or "")]
    for block in data.get("lists") or []:
        parts.append(f"{block.get('text', '')}:")
        parts.append(html_to_text(block.get("content") or ""))
    parts.append(data.get("additionalPlain") or html_to_text(data.get("additional") or ""))
    description = "\n".join(p for p in parts if p and p.strip())

    categories = data.get("categories") or {}
    salary = None
    salary_range = data.get("salaryRange") or {}
    if salary_range.get("min") is not None or salary_range.get("max") is not None:
        salary = Salary(
            minimum=salary_range.get("min"),
            maximum=salary_range.get("max"),
            currency=salary_range.get("currency") or "USD",
            period=_INTERVAL.get(salary_range.get("interval") or "", SalaryPeriod.YEAR),
        )
    posted_at = None
    if isinstance(data.get("createdAt"), int | float):
        posted_at = datetime.fromtimestamp(data["createdAt"] / 1000, tz=UTC)
    hosted = data.get("hostedUrl")
    return RawJobPosting(
        title=title,
        company=company,
        description=description,
        location=categories.get("location"),
        posting_url=hosted,
        application_url=data.get("applyUrl") or (f"{hosted}/apply" if hosted else None),
        source=JobSource.LEVER,
        external_id=f"{company.lower()}:{posting_id}",
        employment_type=_employment_type(categories.get("commitment")),
        remote_type=_WORKPLACE.get((data.get("workplaceType") or "").lower()),
        salary=salary,
        department=categories.get("team") or categories.get("department"),
        posted_at=posted_at,
    )


def _pretty_company(slug: str) -> str:
    return slug.replace("-", " ").replace("_", " ").title()


class LeverSource(UrlJobSource):
    name = "lever"

    def can_handle(self, url: str) -> bool:
        return parse_lever_url(url) is not None

    def fetch(self, url: str) -> RawJobPosting:
        parsed = parse_lever_url(url)
        if parsed is None:
            raise IngestionError(f"Not a Lever job URL: {url}")
        slug, posting_id, eu = parsed
        data = self.http.get_json(f"{_api_base(eu)}/{slug}/{posting_id}")
        raw = posting_from_api(data, company=_pretty_company(slug))
        return raw.model_copy(update={"external_id": f"{slug}:{posting_id}"})


class LeverBoard(BoardJobSource):
    name = "lever"

    def list_postings(self, board: str) -> list[RawJobPosting]:
        data = self.http.get_json(f"{_api_base(False)}/{board}", params={"mode": "json"})
        if not isinstance(data, list):
            raise IngestionError(f"Unexpected Lever board response for '{board}'")
        company = _pretty_company(board)
        return [
            posting_from_api(item, company=company).model_copy(
                update={"external_id": f"{board}:{item.get('id')}"}
            )
            for item in data
        ]
