"""Generic web-page source.

Many career sites publish a schema.org ``JobPosting`` in JSON-LD for search engines;
we read that when present. Pages that embed a Greenhouse board are redirected to the
Greenhouse API. Anything else fails clearly with a pointer to ``job paste``.
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup

from job_assistant.errors import IngestionError
from job_assistant.ingestion.base import UrlJobSource
from job_assistant.ingestion.greenhouse import EMBED_BOARD, GreenhouseSource
from job_assistant.models.enums import EmploymentType, JobSource, RemoteType, SalaryPeriod
from job_assistant.models.job import RawJobPosting, Salary
from job_assistant.utils.text import html_to_text

_EMPLOYMENT = {
    "FULL_TIME": EmploymentType.FULL_TIME,
    "PART_TIME": EmploymentType.PART_TIME,
    "CONTRACTOR": EmploymentType.CONTRACT,
    "TEMPORARY": EmploymentType.TEMPORARY,
    "INTERN": EmploymentType.INTERNSHIP,
}
_UNITS = {"YEAR": SalaryPeriod.YEAR, "HOUR": SalaryPeriod.HOUR, "MONTH": SalaryPeriod.MONTH}
_PASTE_HINT = "Use `job-assistant job paste --title ... --company ... --url URL < posting.txt`."


def _iter_jsonld(soup: BeautifulSoup) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(script.string or script.get_text() or "")
        except (json.JSONDecodeError, TypeError):
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                if "@graph" in node and isinstance(node["@graph"], list):
                    stack.extend(node["@graph"])
                items.append(node)
            elif isinstance(node, list):
                stack.extend(node)
    return items


def _is_job_posting(node: dict[str, Any]) -> bool:
    kind = node.get("@type")
    kinds = kind if isinstance(kind, list) else [kind]
    return "JobPosting" in kinds


def _location(node: dict[str, Any]) -> str | None:
    locations = node.get("jobLocation")
    if isinstance(locations, dict):
        locations = [locations]
    names: list[str] = []
    for loc in locations or []:
        address = (loc or {}).get("address") or {}
        if isinstance(address, str):
            names.append(address)
            continue
        country = address.get("addressCountry")
        if isinstance(country, dict):
            country = country.get("name")
        parts = [address.get("addressLocality"), address.get("addressRegion"), country]
        name = ", ".join(p for p in parts if p)
        if name:
            names.append(name)
    return "; ".join(names) or None


def _salary(node: dict[str, Any]) -> Salary | None:
    base = node.get("baseSalary")
    if not isinstance(base, dict):
        return None
    value = base.get("value")
    lo = hi = None
    unit = "YEAR"
    if isinstance(value, dict):
        lo, hi = value.get("minValue"), value.get("maxValue")
        if lo is None and hi is None:
            lo = value.get("value")
        unit = (value.get("unitText") or unit).upper()
    elif isinstance(value, int | float):
        lo = value
    try:
        return Salary(
            minimum=round(float(lo)) if lo is not None else None,
            maximum=round(float(hi)) if hi is not None else None,
            currency=base.get("currency") or "USD",
            period=_UNITS.get(unit, SalaryPeriod.YEAR),
        )
    except (TypeError, ValueError):
        return None


def posting_from_jsonld(node: dict[str, Any], url: str) -> RawJobPosting:
    org = node.get("hiringOrganization")
    company = org.get("name") if isinstance(org, dict) else org
    title = node.get("title")
    if not title or not company:
        raise IngestionError(
            "JobPosting JSON-LD is missing title or hiringOrganization.", hint=_PASTE_HINT
        )
    employment = node.get("employmentType")
    if isinstance(employment, list):
        employment = employment[0] if employment else None
    remote = RemoteType.REMOTE if node.get("jobLocationType") == "TELECOMMUTE" else None
    identifier = node.get("identifier")
    external = identifier.get("value") if isinstance(identifier, dict) else None
    return RawJobPosting(
        title=str(title),
        company=str(company),
        description=html_to_text(str(node.get("description") or "")),
        location=_location(node),
        posting_url=url,
        application_url=node.get("url") or url,
        source=JobSource.WEB,
        external_id=str(external) if external else None,
        employment_type=_EMPLOYMENT.get(str(employment).upper()) if employment else None,
        remote_type=remote,
        salary=_salary(node),
    )


def parse_job_page(html: str, url: str) -> RawJobPosting:
    """Parse a posting from arbitrary HTML via JSON-LD (raises IngestionError otherwise)."""
    soup = BeautifulSoup(html, "html.parser")
    for node in _iter_jsonld(soup):
        if _is_job_posting(node):
            return posting_from_jsonld(node, url)
    raise IngestionError(
        f"No machine-readable job posting found at {url}.",
        hint=_PASTE_HINT,
    )


class WebPageSource(UrlJobSource):
    """Fallback source for any http(s) URL."""

    name = "web"

    def can_handle(self, url: str) -> bool:
        return urlsplit(url).scheme in ("http", "https")

    def fetch(self, url: str) -> RawJobPosting:
        final_url, html = self.http.get_html(url)
        # Company career pages often embed Greenhouse: ?gh_jid=123 + embed script.
        gh_jid = parse_qs(urlsplit(final_url).query).get("gh_jid") or parse_qs(
            urlsplit(url).query
        ).get("gh_jid")
        board = EMBED_BOARD.search(html)
        if gh_jid and board:
            raw = GreenhouseSource(self.http).fetch_by_id(board.group(1), gh_jid[0])
            return raw.model_copy(update={"posting_url": url})
        return parse_job_page(html, final_url)
