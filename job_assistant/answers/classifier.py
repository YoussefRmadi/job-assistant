"""Classify application questions into categories.

Sensitive / legally significant categories are checked FIRST so that, for example,
"Have you ever been convicted of a felony? Please provide your full name" is treated as
criminal history, not as a name field.
"""

from __future__ import annotations

import re
from enum import StrEnum

from job_assistant.utils.text import normalize_text


class QuestionCategory(StrEnum):
    # profile-backed
    FULL_NAME = "full_name"
    FIRST_NAME = "first_name"
    LAST_NAME = "last_name"
    PREFERRED_NAME = "preferred_name"
    EMAIL = "email"
    PHONE = "phone"
    LOCATION = "location"
    CITY = "city"
    STATE = "state"
    COUNTRY = "country"
    ADDRESS = "address"
    POSTAL_CODE = "postal_code"
    LINKEDIN = "linkedin"
    GITHUB = "github"
    PORTFOLIO = "portfolio"
    WEBSITE = "website"
    CURRENT_COMPANY = "current_company"
    CURRENT_TITLE = "current_title"
    SCHOOL = "school"
    DEGREE = "degree"
    DISCIPLINE = "discipline"
    YEARS_EXPERIENCE = "years_experience"
    RESUME_UPLOAD = "resume_upload"
    COVER_LETTER = "cover_letter"
    # screening (answer memory)
    START_DATE = "start_date"
    RELOCATION = "relocation"
    REFERRAL_SOURCE = "referral_source"
    PREVIOUSLY_EMPLOYED = "previously_employed"
    WHY_COMPANY = "why_company"
    WHY_ROLE = "why_role"
    ADDITIONAL_INFO = "additional_info"
    OPEN_ENDED = "open_ended"
    # sensitive / legally significant
    WORK_AUTHORIZATION = "work_authorization"
    SPONSORSHIP = "sponsorship"
    SALARY_EXPECTATION = "salary_expectation"
    GENDER = "gender"
    RACE_ETHNICITY = "race_ethnicity"
    HISPANIC_LATINO = "hispanic_latino"
    SEXUAL_ORIENTATION = "sexual_orientation"
    PRONOUNS = "pronouns"
    VETERAN_STATUS = "veteran_status"
    DISABILITY_STATUS = "disability_status"
    AGE = "age"
    CRIMINAL_HISTORY = "criminal_history"
    CONFLICT_OF_INTEREST = "conflict_of_interest"
    NON_COMPETE = "non_compete"
    BACKGROUND_CHECK = "background_check"
    DRUG_TEST = "drug_test"
    SECURITY_CLEARANCE = "security_clearance"
    ATTESTATION = "attestation"  # "I certify that...", privacy consents
    OTHER = "other"


SENSITIVE_CATEGORIES: frozenset[QuestionCategory] = frozenset(
    {
        QuestionCategory.WORK_AUTHORIZATION,
        QuestionCategory.SPONSORSHIP,
        QuestionCategory.SALARY_EXPECTATION,
        QuestionCategory.GENDER,
        QuestionCategory.RACE_ETHNICITY,
        QuestionCategory.HISPANIC_LATINO,
        QuestionCategory.SEXUAL_ORIENTATION,
        QuestionCategory.PRONOUNS,
        QuestionCategory.VETERAN_STATUS,
        QuestionCategory.DISABILITY_STATUS,
        QuestionCategory.AGE,
        QuestionCategory.CRIMINAL_HISTORY,
        QuestionCategory.CONFLICT_OF_INTEREST,
        QuestionCategory.NON_COMPETE,
        QuestionCategory.BACKGROUND_CHECK,
        QuestionCategory.DRUG_TEST,
        QuestionCategory.SECURITY_CLEARANCE,
        QuestionCategory.ATTESTATION,
    }
)

# Categories whose approved answer can be reused for *any* question of the same category
# (opt-in per saved answer). Open-ended, company-specific questions are excluded.
CATEGORY_REUSABLE: frozenset[QuestionCategory] = frozenset(
    {
        QuestionCategory.START_DATE,
        QuestionCategory.RELOCATION,
        QuestionCategory.REFERRAL_SOURCE,
        QuestionCategory.PREVIOUSLY_EMPLOYED,
        QuestionCategory.YEARS_EXPERIENCE,
        *SENSITIVE_CATEGORIES,
    }
) - {QuestionCategory.ATTESTATION}

_R = QuestionCategory
# Ordered: first match wins. Sensitive rules come first.
_RULES: list[tuple[QuestionCategory, str]] = [
    (_R.CRIMINAL_HISTORY, r"convict|felony|misdemeanor|criminal|arrest|offen[cs]e"),
    (_R.DISABILITY_STATUS, r"disabilit"),
    (_R.VETERAN_STATUS, r"veteran|military service|armed forces|protected veteran"),
    (_R.HISPANIC_LATINO, r"hispanic|latin[oax]"),
    (_R.RACE_ETHNICITY, r"\brace\b|ethnic"),
    (_R.SEXUAL_ORIENTATION, r"sexual orientation|lgbt"),
    (_R.GENDER, r"\bgender\b|\bsex\b|transgender"),
    (_R.PRONOUNS, r"pronoun"),
    (_R.AGE, r"\bage\b|date of birth|\bdob\b|years of age|\bover 18\b|at least 18"),
    (_R.SPONSORSHIP, r"sponsor|\bvisa\b|h ?1 ?b|immigration"),
    (
        _R.WORK_AUTHORIZATION,
        r"authori[sz]ed to work|work authori[sz]ation|legally (?:eligible|"
        r"authori[sz]ed|able)|eligib\w* to work|right to work|work permit|"
        r"citizenship|citizen\b",
    ),
    (
        _R.SALARY_EXPECTATION,
        r"salary|compensation|pay expectation|desired pay|expected pay|"
        r"\bwage\b|pay range|remuneration",
    ),
    (_R.NON_COMPETE, r"non ?compete|non ?solicit|restrictive covenant"),
    (
        _R.CONFLICT_OF_INTEREST,
        r"conflict of interest|related to (?:any|an) employee|relatives? "
        r"(?:who )?work",
    ),
    (_R.BACKGROUND_CHECK, r"background (?:check|screen|investigation)"),
    (_R.DRUG_TEST, r"drug (?:test|screen)"),
    (_R.SECURITY_CLEARANCE, r"clearance|\bts ?sci\b|polygraph"),
    (
        _R.ATTESTATION,
        r"i certify|i acknowledge|i agree|i understand|i consent|i confirm|"
        r"i attest|privacy (?:policy|notice)|terms of|consent to|gdpr|"
        r"accurate and complete|arbitrat|\bagreement\b|\bpolicy\b",
    ),
    # files
    (_R.RESUME_UPLOAD, r"resume|\bcv\b|curriculum vitae"),
    (_R.COVER_LETTER, r"cover letter"),
    # identity/contact
    (_R.PREFERRED_NAME, r"preferred (?:first )?name|nickname|name you (?:go|prefer)"),
    (_R.FIRST_NAME, r"first name|given name|forename"),
    (_R.LAST_NAME, r"last name|family name|surname"),
    (_R.FULL_NAME, r"^(?:full |legal )?name$|full name|legal name|your name"),
    (_R.EMAIL, r"e ?mail"),
    (_R.PHONE, r"phone|mobile|cell|telephone"),
    (_R.LINKEDIN, r"linkedin"),
    (_R.GITHUB, r"github|gitlab"),
    (_R.PORTFOLIO, r"portfolio"),
    (_R.WEBSITE, r"website|personal site|\burl\b|twitter|other link|blog"),
    (_R.POSTAL_CODE, r"zip|postal code|post code"),
    (_R.ADDRESS, r"street|address"),
    (_R.CITY, r"^city\b|\bcity$|city of residence"),
    (_R.STATE, r"^state\b|province|region$"),
    (_R.COUNTRY, r"^country|country of residence"),
    (_R.LOCATION, r"\blocation\b|where (?:are you|do you) (?:located|live|based)|current city"),
    # background
    (
        _R.CURRENT_COMPANY,
        r"current (?:company|employer)|most recent (?:company|employer)|"
        r"^company$|^employer$|^organization$",
    ),
    (
        _R.CURRENT_TITLE,
        r"current (?:job )?title|current role|most recent title|^title$|"
        r"^job title$",
    ),
    (_R.SCHOOL, r"school|university|college|institution"),
    (_R.DEGREE, r"\bdegree\b"),
    (_R.DISCIPLINE, r"discipline|major|field of study"),
    (_R.YEARS_EXPERIENCE, r"years of (?:professional |relevant |work )?experience|how many years"),
    # screening
    (
        _R.START_DATE,
        r"start date|when can you start|earliest\b.*\bstart|notice period|"
        r"availability",
    ),
    (_R.RELOCATION, r"relocat"),
    (
        _R.REFERRAL_SOURCE,
        r"how did you hear|where did you (?:hear|find|learn)|referr|"
        r"source of application",
    ),
    (
        _R.PREVIOUSLY_EMPLOYED,
        r"previously (?:been )?employed|worked (?:for|at) \w+ before|"
        r"interviewed (?:at|with)|applied (?:to|at) \w+ before|"
        r"former employee|ever worked",
    ),
    (
        _R.WHY_COMPANY,
        r"why (?:do you want to|are you interested in|would you like to) "
        r"(?:work|join)|why \w+\??$|what excites you|why us",
    ),
    (
        _R.WHY_ROLE,
        r"why (?:this|the) (?:role|position)|interest(?:ed)? in (?:this|the) "
        r"(?:role|position)",
    ),
    (_R.ADDITIONAL_INFO, r"additional information|anything else|cover note|comments"),
]
_COMPILED = [(cat, re.compile(pattern)) for cat, pattern in _RULES]

_HINT_ALIASES = {c.value: c for c in QuestionCategory}


def classify_question(
    label: str, *, hint: str | None = None, long_text: bool = False
) -> QuestionCategory:
    """Classify a form label. ``hint`` (from a known ATS field id) wins when valid."""
    text = normalize_text(label)
    # Sensitive rules are always evaluated, even if an adapter hint exists, so a mislabeled
    # hint can never downgrade a sensitive question.
    for category, pattern in _COMPILED:
        if category not in SENSITIVE_CATEGORIES:
            break
        if pattern.search(text):
            return category
    if hint and hint in _HINT_ALIASES:
        return _HINT_ALIASES[hint]
    for category, pattern in _COMPILED:
        if category in SENSITIVE_CATEGORIES:
            continue
        if pattern.search(text):
            return category
    if long_text or text.endswith("?") or len(text.split()) > 8:
        return QuestionCategory.OPEN_ENDED
    return QuestionCategory.OTHER


def is_sensitive(category: QuestionCategory | str) -> bool:
    try:
        return QuestionCategory(category) in SENSITIVE_CATEGORIES
    except ValueError:
        return False
