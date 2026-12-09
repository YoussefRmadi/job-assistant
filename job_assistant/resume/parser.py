"""Heuristic resume structuring.

Splits resume text into sections by common headings and detects contact details and
skills. Everything returned is copied verbatim from the text; nothing is inferred.
"""

from __future__ import annotations

import re

from job_assistant.matching.skills import detect_skills
from job_assistant.models.resume import ResumeData, ResumeSection

_HEADINGS = {
    "summary": ["summary", "professional summary", "profile", "objective", "about me"],
    "experience": [
        "experience",
        "work experience",
        "professional experience",
        "employment history",
        "work history",
        "relevant experience",
    ],
    "education": ["education", "academic background", "education and training"],
    "skills": [
        "skills",
        "technical skills",
        "core competencies",
        "technologies",
        "skills and technologies",
        "tools",
    ],
    "projects": ["projects", "selected projects", "personal projects", "academic projects"],
    "certifications": [
        "certifications",
        "certificates",
        "licenses and certifications",
        "licenses & certifications",
    ],
    "awards": ["awards", "honors", "honors and awards", "achievements"],
    "publications": ["publications"],
    "volunteering": ["volunteer", "volunteering", "volunteer experience", "leadership"],
}
_HEADING_LOOKUP = {
    alias: canonical for canonical, aliases in _HEADINGS.items() for alias in aliases
}

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE = re.compile(r"(?:\+?\d{1,2}[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}")
_URL = re.compile(
    r"(?:https?://)?(?:www\.)?(?:linkedin\.com|github\.com|gitlab\.com)/[\w\-/.%]+"
    r"|https?://[\w.-]+\.[a-z]{2,}[\w\-/.%?=&#]*",
    re.IGNORECASE,
)


def _heading_for(line: str) -> str | None:
    key = re.sub(r"[^a-z& ]", "", line.strip().lower()).strip()
    if not key or len(key) > 40:
        return None
    return _HEADING_LOOKUP.get(key)


def parse_resume_text(text: str) -> ResumeData:
    """Structure plain resume text into sections, contact info and detected skills."""
    sections: list[ResumeSection] = []
    current = ResumeSection(heading="header")
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        heading = _heading_for(line)
        if heading:
            if current.lines or current.heading != "header":
                sections.append(current)
            current = ResumeSection(heading=heading)
            continue
        current.lines.append(line)
    sections.append(current)

    email = _EMAIL.search(text)
    phone = _PHONE.search(text)
    links = sorted({m.group(0).rstrip(".,;") for m in _URL.finditer(text)})

    data = ResumeData(
        contact_email=email.group(0) if email else None,
        contact_phone=phone.group(0).strip() if phone else None,
        links=links,
        skills=detect_skills(text),
        sections=[s for s in sections if s.lines],
    )
    for required_section in ("experience", "education", "skills"):
        if data.section(required_section) is None:
            data.unknown.append(f"No '{required_section}' section detected")
    if not data.contact_email:
        data.unknown.append("No email address detected")
    return data
