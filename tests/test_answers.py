"""Question classification and answer memory."""

from __future__ import annotations

import pytest

from job_assistant.answers.classifier import (
    SENSITIVE_CATEGORIES,
    QuestionCategory,
    classify_question,
    is_sensitive,
)
from job_assistant.answers.memory import AnswerMemory
from job_assistant.database.base import Database
from job_assistant.database.repositories import AnswerRepository
from job_assistant.models.enums import AnswerPolicy

Q = QuestionCategory


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("First Name", Q.FIRST_NAME),
        ("Last Name", Q.LAST_NAME),
        ("Full name", Q.FULL_NAME),
        ("Email", Q.EMAIL),
        ("Phone", Q.PHONE),
        ("LinkedIn Profile", Q.LINKEDIN),
        ("GitHub URL", Q.GITHUB),
        ("Resume/CV", Q.RESUME_UPLOAD),
        ("Cover Letter", Q.COVER_LETTER),
        ("Current company", Q.CURRENT_COMPANY),
        ("School", Q.SCHOOL),
        ("Degree", Q.DEGREE),
        ("Location (City)", Q.CITY),
        ("Location", Q.LOCATION),
        ("How did you hear about this job?", Q.REFERRAL_SOURCE),
        ("When can you start?", Q.START_DATE),
        ("When is the earliest you would want to start working with us?", Q.START_DATE),
        ("Are you open to relocation for this role?", Q.RELOCATION),
        ("Have you ever interviewed at Acme before?", Q.PREVIOUSLY_EMPLOYED),
        ("Why do you want to work at Acme?", Q.WHY_COMPANY),
        ("Why Acme?", Q.WHY_COMPANY),
        ("Tell us about a project you are proud of", Q.OPEN_ENDED),
    ],
)
def test_classify_regular(label: str, expected: QuestionCategory) -> None:
    assert classify_question(label) == expected
    assert not is_sensitive(expected)


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("Are you legally authorized to work in the United States?", Q.WORK_AUTHORIZATION),
        (
            "Will you now or in the future require sponsorship for employment visa status?",
            Q.SPONSORSHIP,
        ),
        ("What are your salary expectations?", Q.SALARY_EXPECTATION),
        ("Desired compensation", Q.SALARY_EXPECTATION),
        ("Gender", Q.GENDER),
        ("Are you Hispanic/Latino?", Q.HISPANIC_LATINO),
        ("Race", Q.RACE_ETHNICITY),
        ("Veteran Status", Q.VETERAN_STATUS),
        ("Disability Status", Q.DISABILITY_STATUS),
        ("Have you ever been convicted of a felony?", Q.CRIMINAL_HISTORY),
        ("Are you bound by a non-compete agreement?", Q.NON_COMPETE),
        ("Do you have any relatives who work at Acme?", Q.CONFLICT_OF_INTEREST),
        ("Do you consent to a background check?", Q.BACKGROUND_CHECK),
        ("Do you hold an active security clearance?", Q.SECURITY_CLEARANCE),
        ("I acknowledge that I have read the privacy policy", Q.ATTESTATION),
        ("Agreement to Arbitrate", Q.ATTESTATION),
        ("Are you at least 18 years of age?", Q.AGE),
    ],
)
def test_classify_sensitive(label: str, expected: QuestionCategory) -> None:
    assert classify_question(label) == expected
    assert is_sensitive(expected)


def test_sensitive_wins_over_adapter_hint() -> None:
    # A mis-hinted field must never downgrade a sensitive question.
    assert (
        classify_question("Have you been convicted of a crime?", hint="full_name")
        == Q.CRIMINAL_HISTORY
    )


def test_hint_used_for_ambiguous_labels() -> None:
    assert classify_question("Attach", hint="resume_upload") == Q.RESUME_UPLOAD


def test_all_legally_significant_categories_are_sensitive() -> None:
    for cat in (
        Q.DISABILITY_STATUS,
        Q.VETERAN_STATUS,
        Q.GENDER,
        Q.RACE_ETHNICITY,
        Q.CRIMINAL_HISTORY,
        Q.WORK_AUTHORIZATION,
        Q.SPONSORSHIP,
        Q.SALARY_EXPECTATION,
        Q.CONFLICT_OF_INTEREST,
        Q.NON_COMPETE,
        Q.BACKGROUND_CHECK,
    ):
        assert cat in SENSITIVE_CATEGORIES


def test_answer_memory_exact_similar_and_category(db: Database) -> None:
    with db.session() as session:
        repo = AnswerRepository(session)
        repo.add(
            question="How did you hear about this job?",
            answer="Company website",
            category=Q.REFERRAL_SOURCE.value,
            policy=AnswerPolicy.AUTO_APPROVED,
            reuse_for_category=True,
        )
        repo.add(
            question="Why do you want to work at Acme?",
            answer="Acme-specific text",
            category=Q.WHY_COMPANY.value,
            policy=AnswerPolicy.REVIEW_REQUIRED,
            reuse_for_category=True,
        )
    with db.session() as session:
        memory = AnswerMemory(AnswerRepository(session))
        exact = memory.lookup("How did you hear about this job?", Q.REFERRAL_SOURCE)
        assert exact is not None and exact.match == "exact"
        similar = memory.lookup("How did you hear about this job ?!", Q.REFERRAL_SOURCE)
        assert similar is not None and similar.match in ("exact", "similar")
        category = memory.lookup("Where did you find this posting?", Q.REFERRAL_SOURCE)
        assert category is not None and category.match == "category"
        # Company-specific open questions are never reused across companies by category.
        assert memory.lookup("Why do you want to work at Globex?", Q.WHY_COMPANY) is None


def test_saving_same_question_updates_instead_of_duplicating(db: Database) -> None:
    with db.session() as session:
        repo = AnswerRepository(session)
        a = repo.add(
            question="Start date?",
            answer="2 weeks",
            category="start_date",
            policy=AnswerPolicy.REVIEW_REQUIRED,
        )
        b = repo.add(
            question="start date",
            answer="1 month",
            category="start_date",
            policy=AnswerPolicy.AUTO_APPROVED,
        )
        assert a.id == b.id
        assert len(repo.list()) == 1 and repo.get(a.id).answer == "1 month"
