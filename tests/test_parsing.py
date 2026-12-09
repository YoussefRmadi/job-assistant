"""Job parsing: heuristic extraction and source adapters (offline, via mock transport)."""

from __future__ import annotations

import json

import httpx
import pytest

from job_assistant.errors import FetchBlockedError, IngestionError
from job_assistant.extraction.heuristic import (
    extract_employment_type,
    extract_remote,
    extract_requirements,
    extract_salary,
    extract_years,
)
from job_assistant.ingestion.greenhouse import GreenhouseSource, parse_greenhouse_url
from job_assistant.ingestion.lever import LeverSource, parse_lever_url
from job_assistant.ingestion.registry import source_for_url
from job_assistant.ingestion.web import WebPageSource, parse_job_page
from job_assistant.matching.skills import detect_skills, normalize_skill, skill_in_text
from job_assistant.models.enums import (
    EducationLevel,
    EmploymentType,
    JobSource,
    RemoteType,
    SalaryPeriod,
)
from job_assistant.utils.http import HttpClient
from job_assistant.utils.text import canonicalize_url, html_to_text

JD = """Senior Backend Engineer
We are a remote-first company. This is a full-time position.
Compensation: $140,000 - $170,000 per year

What you'll do:
- Build services in Go
Requirements:
- 3+ years of professional experience with Python
- Strong SQL and PostgreSQL skills
- Bachelor\u2019s degree in Computer Science or equivalent
Nice to have:
- Kubernetes and Terraform
- AWS experience is a plus
Benefits:
- Health insurance
"""


def test_extract_requirements_sections() -> None:
    req = extract_requirements(JD)
    assert req.required_skills == ["python", "sql", "postgresql"]
    assert set(req.preferred_skills) == {"kubernetes", "terraform", "aws"}
    assert req.min_years_experience == 3
    assert req.education_level == EducationLevel.BACHELOR  # curly apostrophe handled
    assert req.remote_type == RemoteType.REMOTE
    assert req.employment_type == EmploymentType.FULL_TIME
    assert req.salary is not None and (req.salary.minimum, req.salary.maximum) == (140000, 170000)


def test_skills_without_sections_default_to_required() -> None:
    req = extract_requirements("We use Python and React every day. Hybrid in Austin.")
    assert req.required_skills == ["python", "react"]
    assert req.preferred_skills == []
    assert req.remote_type == RemoteType.HYBRID


def test_inline_preferred_cue() -> None:
    req = extract_requirements("Requirements:\n- Java\n- Docker experience preferred")
    assert "java" in req.required_skills
    assert "docker" in req.preferred_skills


@pytest.mark.parametrize(
    ("text", "years"),
    [
        ("5+ years of experience in backend development", 5),
        ("Minimum of two years experience", 2),
        ("3-5 years of relevant experience", 3),
        ("Experience: 4 years building APIs", 4),
        ("Our company is 10 years old", None),
    ],
)
def test_extract_years(text: str, years: float | None) -> None:
    assert extract_years(text) == years


@pytest.mark.parametrize(
    ("text", "lo", "hi", "period"),
    [
        ("$120k - $150k", 120000, 150000, SalaryPeriod.YEAR),
        ("$45 - $60 per hour", 45, 60, SalaryPeriod.HOUR),
        ("Salary: $95,000", 95000, None, SalaryPeriod.YEAR),
    ],
)
def test_extract_salary(text: str, lo: int, hi: int | None, period: SalaryPeriod) -> None:
    salary = extract_salary(text)
    assert salary is not None
    assert (salary.minimum, salary.maximum, salary.period) == (lo, hi, period)


def test_extract_salary_ignores_small_amounts() -> None:
    assert extract_salary("We offer a $500 home office stipend") is None


def test_remote_and_employment_type() -> None:
    assert extract_remote("This role is on-site in our NYC office") == RemoteType.ONSITE
    assert extract_remote("Nothing about it") == RemoteType.UNKNOWN
    assert extract_employment_type("Summer Internship 2027") == EmploymentType.INTERNSHIP
    assert extract_employment_type("6-month contract role") == EmploymentType.CONTRACT


def test_skill_detection_is_grounded_and_avoids_false_positives() -> None:
    assert detect_skills("We love golang, K8s and Node.js") == ["go", "kubernetes", "node.js"]
    assert "c" not in detect_skills("Candidates should communicate clearly")
    assert "r" not in detect_skills("R&D team")
    assert normalize_skill("Postgres") == "postgresql"
    assert skill_in_text("postgresql", "We use Postgres")
    assert not skill_in_text("kubernetes", "We use Docker")


def test_html_to_text_handles_escaped_html() -> None:
    text = html_to_text("&lt;p&gt;Hello&lt;/p&gt;&lt;ul&gt;&lt;li&gt;Python&lt;/li&gt;&lt;/ul&gt;")
    assert "Hello" in text and "- Python" in text


def test_canonicalize_url() -> None:
    a = canonicalize_url("http://www.Example.com/jobs/1/?utm_source=x&b=2&a=1#frag")
    b = canonicalize_url("https://example.com/jobs/1?a=1&b=2")
    assert a == b
    lever = canonicalize_url("https://jobs.lever.co/acme/1234/apply")
    assert lever == canonicalize_url("https://jobs.lever.co/acme/1234")


# --- source adapters with mocked HTTP ---------------------------------------------
GH_JOB = {
    "id": 4012345,
    "title": "Backend Engineer",
    "updated_at": "2026-09-01T10:00:00-04:00",
    "location": {"name": "Chicago, IL"},
    "content": "&lt;p&gt;Requirements:&lt;/p&gt;&lt;ul&gt;&lt;li&gt;3+ years of experience with "
    "Python&lt;/li&gt;&lt;/ul&gt;",
    "absolute_url": "https://acme.com/careers?gh_jid=4012345",
    "departments": [{"name": "Engineering"}],
}
LEVER_ID = "0f8c7c1e-9d2b-4b1a-8a4e-2f1c3d4e5f60"
LEVER_JOB = {
    "id": LEVER_ID,
    "text": "Data Engineer",
    "categories": {"commitment": "Full-time", "location": "Remote - US", "team": "Data"},
    "descriptionPlain": "We build pipelines.",
    "description": "<p>We build pipelines.</p>",
    "lists": [{"text": "Requirements", "content": "<li>Python</li><li>Airflow</li>"}],
    "additionalPlain": "",
    "hostedUrl": f"https://jobs.lever.co/acme/{LEVER_ID}",
    "applyUrl": f"https://jobs.lever.co/acme/{LEVER_ID}/apply",
    "workplaceType": "remote",
    "salaryRange": {"currency": "USD", "interval": "per-year-salary", "min": 120000, "max": 150000},
    "createdAt": 1756700000000,
}


def _client(routes: dict[str, tuple[int, object]]) -> HttpClient:
    def handler(request: httpx.Request) -> httpx.Response:
        key = str(request.url).split("?")[0]
        status, body = routes.get(key, (404, {}))
        if isinstance(body, str):
            return httpx.Response(status, text=body)
        return httpx.Response(status, json=body)

    return HttpClient(transport=httpx.MockTransport(handler))


def test_greenhouse_url_parsing() -> None:
    assert parse_greenhouse_url("https://job-boards.greenhouse.io/acme/jobs/123") == ("acme", "123")
    assert parse_greenhouse_url("https://boards.greenhouse.io/acme/jobs/123?t=1") == ("acme", "123")
    assert parse_greenhouse_url(
        "https://boards.greenhouse.io/embed/job_app?for=acme&token=123"
    ) == ("acme", "123")
    assert parse_greenhouse_url("https://example.com/jobs/123") is None


def test_greenhouse_source() -> None:
    http = _client(
        {
            "https://boards-api.greenhouse.io/v1/boards/acme/jobs/4012345": (200, GH_JOB),
            "https://boards-api.greenhouse.io/v1/boards/acme": (200, {"name": "Acme Inc"}),
        }
    )
    raw = GreenhouseSource(http).fetch("https://job-boards.greenhouse.io/acme/jobs/4012345")
    assert raw.company == "Acme Inc"
    assert raw.source == JobSource.GREENHOUSE
    assert raw.external_id == "acme:4012345"
    assert raw.application_url == "https://job-boards.greenhouse.io/acme/jobs/4012345"
    assert raw.posting_url == GH_JOB["absolute_url"]
    assert "3+ years of experience with Python" in raw.description


def test_lever_source() -> None:
    assert parse_lever_url(f"https://jobs.lever.co/acme/{LEVER_ID}/apply") == (
        "acme",
        LEVER_ID,
        False,
    )
    http = _client({f"https://api.lever.co/v0/postings/acme/{LEVER_ID}": (200, LEVER_JOB)})
    raw = LeverSource(http).fetch(f"https://jobs.lever.co/acme/{LEVER_ID}")
    assert raw.title == "Data Engineer"
    assert raw.remote_type == RemoteType.REMOTE
    assert raw.employment_type == EmploymentType.FULL_TIME
    assert raw.salary is not None and raw.salary.maximum == 150000
    assert "Airflow" in raw.description
    assert raw.application_url and raw.application_url.endswith("/apply")


def test_json_ld_parsing() -> None:
    posting = {
        "@context": "https://schema.org",
        "@type": "JobPosting",
        "title": "QA Engineer",
        "description": "<p>Test things with Python.</p>",
        "hiringOrganization": {"@type": "Organization", "name": "Globex"},
        "jobLocation": {
            "@type": "Place",
            "address": {"addressLocality": "Austin", "addressRegion": "TX", "addressCountry": "US"},
        },
        "employmentType": "FULL_TIME",
        "baseSalary": {
            "currency": "USD",
            "value": {"minValue": 90000, "maxValue": 110000, "unitText": "YEAR"},
        },
    }
    html = (
        f'<html><script type="application/ld+json">{{"@graph": [{json.dumps(posting)}]}}'
        "</script></html>"
    )
    raw = parse_job_page(html, "https://globex.com/jobs/qa")
    assert (raw.title, raw.company, raw.location) == ("QA Engineer", "Globex", "Austin, TX, US")
    assert raw.employment_type == EmploymentType.FULL_TIME
    assert raw.salary is not None and raw.salary.minimum == 90000


def test_page_without_structured_data_fails_clearly() -> None:
    with pytest.raises(IngestionError) as info:
        parse_job_page("<html><body>Just text</body></html>", "https://x.com/job")
    assert info.value.hint and "job paste" in info.value.hint


def test_blocked_site_is_not_bypassed() -> None:
    http = _client({"https://blocked.example.com/job": (403, "Forbidden")})
    with pytest.raises(FetchBlockedError):
        WebPageSource(http).fetch("https://blocked.example.com/job")
    captcha = _client(
        {"https://c.example.com/job": (200, "<html>Please complete the CAPTCHA</html>")}
    )
    with pytest.raises(FetchBlockedError):
        WebPageSource(captcha).fetch("https://c.example.com/job")


def test_source_registry_prefers_specific_sources() -> None:
    http = HttpClient()
    assert source_for_url("https://job-boards.greenhouse.io/a/jobs/1", http).name == "greenhouse"
    assert source_for_url(f"https://jobs.lever.co/a/{LEVER_ID}", http).name == "lever"
    assert source_for_url("https://example.com/careers/1", http).name == "web"
    http.close()
