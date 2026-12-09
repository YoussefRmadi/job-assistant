"""Deterministic requirement extraction from a job description.

It is fast, offline and grounded (only reports what appears in the text). The LLM
extractor (see :mod:`job_assistant.extraction.pipeline`) refines it when configured.
"""

from __future__ import annotations

import re

from job_assistant.matching.skills import detect_skills
from job_assistant.models.enums import EducationLevel, EmploymentType, RemoteType, SalaryPeriod
from job_assistant.models.job import JobRequirements, Salary
from job_assistant.utils.text import SMART_PUNCTUATION

_PREFERRED_HEADINGS = re.compile(
    r"^\W*(nice[- ]to[- ]haves?|preferred|bonus|pluses|plus|desired|"
    r"preferred (qualifications|skills|experience)|what would make you stand out|"
    r"extra credit|ideally|bonus points)\b",
    re.IGNORECASE,
)
_REQUIRED_HEADINGS = re.compile(
    r"^\W*(requirements|required|qualifications|minimum qualifications|basic qualifications|"
    r"what you('ll)? (bring|need|have)|you have|you bring|must[- ]haves?|who you are|"
    r"about you|skills|required (skills|qualifications|experience)|what we('re)? looking for)\b",
    re.IGNORECASE,
)
_NEUTRAL_HEADINGS = re.compile(
    r"^\W*(about (us|the company|the team|the role)|benefits|perks|what we offer|"
    r"compensation|why join|our (mission|values)|equal opportunity|eeo|"
    r"responsibilities|what you('ll)? do|the role|about the job|how to apply)\b",
    re.IGNORECASE,
)
_PREFERRED_INLINE = re.compile(
    r"\b(preferred|nice to have|a plus|is a plus|bonus|ideally|desirable|familiarity with)\b",
    re.IGNORECASE,
)

_WORD_NUM = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}
_YEARS = re.compile(
    r"(?P<n>\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten)\s*\+?\s*"
    r"(?:(?:-|\u2013|to)\s*\d{1,2}\s*)?\+?\s*(?:years?|yrs?)\b(?P<tail>[^.\n]{0,80})",
    re.IGNORECASE,
)

_SALARY = re.compile(
    r"(?P<cur>[$£€])\s?(?P<lo>\d{1,3}(?:[,.]\d{3})*(?:\.\d+)?)\s?(?P<lok>[kK])?"
    r"(?:\s*(?:-|\u2013|\u2014|to)\s*[$£€]?\s?"
    r"(?P<hi>\d{1,3}(?:[,.]\d{3})*(?:\.\d+)?)\s?(?P<hik>[kK])?)?"
    r"(?P<tail>\s*(?:USD|CAD|EUR|GBP)?\s*(?:per|/|an|a)?\s*(?P<per>hour|hr|year|yr|annum|"
    r"annually|month|mo)?)",
)
_CURRENCIES = {"$": "USD", "£": "GBP", "€": "EUR"}

_EDUCATION_PATTERNS: list[tuple[EducationLevel, re.Pattern[str]]] = [
    (EducationLevel.DOCTORATE, re.compile(r"\b(ph\.?d|doctorate|doctoral)\b", re.I)),
    (
        EducationLevel.MASTER,
        re.compile(r"\b(master'?s|m\.s\.|msc|m\.sc|mba|graduate degree)\b", re.I),
    ),
    (
        EducationLevel.BACHELOR,
        re.compile(
            r"\b(bachelor'?s|b\.s\.|b\.a\.|bsc|b\.sc|undergraduate "
            r"degree|4[- ]year degree|college degree|"
            r"degree in)\b",
            re.I,
        ),
    ),
    (EducationLevel.ASSOCIATE, re.compile(r"\bassociate'?s degree\b", re.I)),
    (EducationLevel.HIGH_SCHOOL, re.compile(r"\b(high school|ged)\b", re.I)),
]


def _is_heading(line: str) -> bool:
    stripped = line.strip().rstrip(":")
    return (
        0 < len(stripped) <= 60
        and not stripped.startswith("-")
        and (line.strip().endswith(":") or len(stripped.split()) <= 6)
    )


def _split_by_importance(description: str) -> tuple[str, str, str]:
    """Split text into (required, preferred, other) buckets using headings and cues."""
    required: list[str] = []
    preferred: list[str] = []
    other: list[str] = []
    bucket = other
    for line in description.splitlines():
        if _is_heading(line):
            if _PREFERRED_HEADINGS.search(line):
                bucket = preferred
                continue
            if _REQUIRED_HEADINGS.search(line):
                bucket = required
                continue
            if _NEUTRAL_HEADINGS.search(line):
                bucket = other
                continue
        if bucket is not preferred and _PREFERRED_INLINE.search(line):
            preferred.append(line)
        else:
            bucket.append(line)
    return "\n".join(required), "\n".join(preferred), "\n".join(other)


def extract_years(text: str) -> float | None:
    """Smallest 'N+ years ... experience' requirement found (None if absent)."""
    values: list[float] = []
    for match in _YEARS.finditer(text):
        tail = match.group("tail").lower()
        context = text[max(0, match.start() - 40) : match.start()].lower()
        if "experience" not in tail and "experience" not in context:
            continue
        if any(word in tail for word in ("old", "of age", "warranty")):
            continue
        raw = match.group("n").lower()
        values.append(float(_WORD_NUM.get(raw, raw)))
    return min(values) if values else None


def _to_number(raw: str, k: str | None) -> int:
    value = float(raw.replace(",", ""))
    if k:
        value *= 1000
    return round(value)


def extract_salary(text: str) -> Salary | None:
    for match in _SALARY.finditer(text):
        lo = _to_number(match.group("lo"), match.group("lok"))
        hi_raw = match.group("hi")
        hi = _to_number(hi_raw, match.group("hik") or match.group("lok")) if hi_raw else None
        per = (match.group("per") or "").lower()
        if per in ("hour", "hr"):
            period = SalaryPeriod.HOUR
        elif per in ("month", "mo"):
            period = SalaryPeriod.MONTH
        else:
            period = SalaryPeriod.YEAR
        # Ignore small amounts that are clearly not salaries (e.g. "$50 stipend").
        if period == SalaryPeriod.YEAR and lo < 10000:
            continue
        if hi is not None and hi < lo:
            lo, hi = hi, lo
        return Salary(
            minimum=lo, maximum=hi, currency=_CURRENCIES[match.group("cur")], period=period
        )
    return None


def extract_education(text: str) -> tuple[EducationLevel | None, str | None]:
    """Minimum education level mentioned, plus the sentence it came from."""
    found: list[tuple[EducationLevel, str]] = []
    for sentence in re.split(r"(?<=[.;\n])", text):
        for level, pattern in _EDUCATION_PATTERNS:
            if pattern.search(sentence):
                found.append((level, sentence.strip()))
                break
    if not found:
        return None, None
    level, sentence = min(found, key=lambda item: item[0].rank)
    return level, sentence[:300]


def extract_remote(text: str, location: str | None = None) -> RemoteType:
    haystack = f"{location or ''}\n{text}".lower()
    if re.search(r"\bhybrid\b", haystack):
        return RemoteType.HYBRID
    if re.search(
        r"\b(fully remote|100% remote|remote[- ]first|remote(?! work(?:ing)? is not)"
        r"|work from home|wfh)\b",
        haystack,
    ):
        if re.search(r"\b(not remote|no remote|non-remote)\b", haystack):
            return RemoteType.ONSITE
        return RemoteType.REMOTE
    if re.search(r"\b(on[- ]?site|in[- ]office|in person)\b", haystack):
        return RemoteType.ONSITE
    return RemoteType.UNKNOWN


def extract_employment_type(text: str) -> EmploymentType:
    lowered = text.lower()
    if re.search(r"\bintern(ship)?\b", lowered):
        return EmploymentType.INTERNSHIP
    if re.search(r"\b(contract|contractor|1099|c2c)\b", lowered):
        return EmploymentType.CONTRACT
    if re.search(r"\bpart[- ]time\b", lowered):
        return EmploymentType.PART_TIME
    if re.search(r"\b(temporary|temp role|seasonal)\b", lowered):
        return EmploymentType.TEMPORARY
    if re.search(r"\bfull[- ]time\b", lowered):
        return EmploymentType.FULL_TIME
    return EmploymentType.UNKNOWN


def extract_requirements(
    description: str, *, title: str = "", location: str | None = None
) -> JobRequirements:
    """Extract structured requirements from a plain-text job description."""
    required_text, preferred_text, other_text = _split_by_importance(description)
    required = detect_skills(required_text)
    preferred = [s for s in detect_skills(preferred_text) if s not in required]
    if not required and not preferred:
        # No recognizable sections: treat all mentioned skills as required.
        required = detect_skills(description)
    elif not required:
        required = [s for s in detect_skills(other_text) if s not in preferred]

    description = description.translate(SMART_PUNCTUATION)
    required_text = required_text.translate(SMART_PUNCTUATION)
    education_level, education_text = extract_education(description)
    years = extract_years(required_text) if required_text else None
    if years is None:
        years = extract_years(description)
    return JobRequirements(
        required_skills=required,
        preferred_skills=preferred,
        min_years_experience=years,
        education_level=education_level,
        education_text=education_text,
        remote_type=extract_remote(description, location),
        employment_type=extract_employment_type(f"{title}\n{description}"),
        salary=extract_salary(description),
        extraction_method="heuristic",
    )
