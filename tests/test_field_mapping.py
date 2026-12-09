"""Field mapping: what gets filled, drafted, or flagged."""

from __future__ import annotations

from pathlib import Path

import pytest

from job_assistant.answers.memory import AnswerMemory
from job_assistant.application.field_mapping import (
    FieldMapper,
    MaterialPaths,
    match_option,
    yes_no_options,
)
from job_assistant.database.base import Database
from job_assistant.database.repositories import AnswerRepository
from job_assistant.llm.grounding import Grounding
from job_assistant.llm.service import LLMService
from job_assistant.models.enums import AnswerPolicy
from job_assistant.models.forms import DecisionStatus, FieldKind, FormField, ValueSource
from job_assistant.models.profile import Profile
from tests.conftest import FakeProvider


def field(
    label: str,
    kind: FieldKind = FieldKind.TEXT,
    required: bool = True,
    options: list[str] | None = None,
    hint: str | None = None,
) -> FormField:
    return FormField(
        key=label.lower().replace(" ", "_")[:30],
        label=label,
        kind=kind,
        required=required,
        options=options or [],
        hint_category=hint,
    )


@pytest.fixture
def mapper_factory(db: Database, tmp_path: Path):  # type: ignore[no-untyped-def]
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4 fake")

    def make(
        profile: Profile, *, llm: LLMService | None = None, answers: list[dict] | None = None
    ) -> FieldMapper:  # type: ignore[type-arg]
        with db.session() as session:
            repo = AnswerRepository(session)
            for a in answers or []:
                repo.add(**a)
        session = db._sessions()  # read-only session for the memory snapshot
        memory = AnswerMemory(AnswerRepository(session))
        session.close()
        return FieldMapper(
            profile,
            memory,
            MaterialPaths(resume=resume),
            llm=llm,
            grounding=Grounding(profile, "Resume text: Python, SQL.", None),
        )

    return make


def test_profile_fields_filled(mapper_factory, profile: Profile) -> None:  # type: ignore[no-untyped-def]
    mapper = mapper_factory(profile)
    decisions = {
        d.field.label: d
        for d in mapper.map_fields(
            [
                field("First Name"),
                field("Last Name"),
                field("Email", FieldKind.EMAIL),
                field("Phone", FieldKind.TEL),
                field("LinkedIn Profile"),
                field("Current company"),
                field("School"),
                field("Resume/CV", FieldKind.FILE),
            ]
        )
    }
    assert decisions["First Name"].value == "Test"
    assert decisions["Last Name"].value == "Person"
    assert decisions["Email"].value == "test.person@example.com"
    assert decisions["LinkedIn Profile"].value == "https://www.linkedin.com/in/test-person"
    assert decisions["Current company"].value == "Acme Corp"
    assert decisions["School"].value == "Test University"
    resume = decisions["Resume/CV"]
    assert resume.status == DecisionStatus.FILLED and resume.source == ValueSource.RESUME_FILE
    assert all(d.status == DecisionStatus.FILLED for d in decisions.values())


def test_missing_profile_value_is_flagged_not_invented(mapper_factory, make_profile) -> None:  # type: ignore[no-untyped-def]
    mapper = mapper_factory(make_profile(phone=None, links={"linkedin": None}))
    phone = mapper.map_field(field("Phone", FieldKind.TEL, required=True))
    linkedin = mapper.map_field(field("LinkedIn Profile", required=False))
    assert phone.status == DecisionStatus.NEEDS_REVIEW and phone.value is None
    assert linkedin.status == DecisionStatus.SKIPPED and linkedin.value is None


@pytest.mark.parametrize(
    "label",
    [
        "Gender",
        "Veteran Status",
        "Disability Status",
        "Are you Hispanic/Latino?",
        "Have you ever been convicted of a felony?",
        "What are your salary expectations?",
        "Are you subject to a non-compete agreement?",
        "I certify that all information is accurate",
    ],
)
def test_sensitive_questions_never_auto_answered(
    mapper_factory,
    profile: Profile,  # type: ignore[no-untyped-def]
    label: str,
) -> None:
    decision = mapper_factory(profile).map_field(
        field(label, FieldKind.SELECT, options=["Yes", "No", "Decline to self identify"])
    )
    assert decision.status == DecisionStatus.SENSITIVE
    assert decision.value is None and not decision.will_fill
    assert decision.sensitive


def test_sensitive_filled_only_with_explicit_auto_approved_answer(
    mapper_factory,  # type: ignore[no-untyped-def]
    profile: Profile,
) -> None:
    answers = [
        {
            "question": "Gender",
            "answer": "Decline To Self Identify",
            "category": "gender",
            "policy": AnswerPolicy.AUTO_APPROVED,
            "reuse_for_category": True,
        },
        {
            "question": "Veteran Status",
            "answer": "I am not a protected veteran",
            "category": "veteran_status",
            "policy": AnswerPolicy.REVIEW_REQUIRED,
        },
    ]
    mapper = mapper_factory(profile, answers=answers)
    gender = mapper.map_field(
        field("Gender", FieldKind.COMBOBOX, options=["Male", "Female", "Decline To Self Identify"])
    )
    assert gender.status == DecisionStatus.FILLED and gender.value == "Decline To Self Identify"
    veteran = mapper.map_field(
        field(
            "Veteran Status",
            FieldKind.SELECT,
            options=["I am not a protected veteran", "Protected"],
        )
    )
    assert veteran.status == DecisionStatus.SENSITIVE and veteran.value is None
    assert "Suggested" in veteran.reason


def test_work_authorization_and_sponsorship_from_explicit_profile(
    mapper_factory,  # type: ignore[no-untyped-def]
    profile: Profile,
) -> None:
    mapper = mapper_factory(profile)
    auth = mapper.map_field(
        field(
            "Are you legally authorized to work in the United States?",
            FieldKind.RADIO,
            options=["Yes", "No"],
        )
    )
    assert auth.status == DecisionStatus.FILLED and auth.value == "Yes"
    spons = mapper.map_field(
        field(
            "Will you now or in the future require visa sponsorship?",
            FieldKind.COMBOBOX,
            options=["Yes", "No"],
        )
    )
    assert spons.value == "No"
    inverted = mapper.map_field(
        field(
            "Can you work in the US without sponsorship?", FieldKind.SELECT, options=["Yes", "No"]
        )
    )
    assert inverted.value == "Yes"


def test_work_authorization_ambiguity_flagged(mapper_factory, make_profile) -> None:  # type: ignore[no-untyped-def]
    mapper = mapper_factory(make_profile())
    canada = mapper.map_field(
        field("Are you authorized to work in Canada?", FieldKind.SELECT, options=["Yes", "No"])
    )
    assert canada.status == DecisionStatus.SENSITIVE
    multi = mapper.map_field(
        field(
            "What is your work authorization status?",
            FieldKind.SELECT,
            options=["US Citizen", "Green Card", "H-1B", "Other"],
        )
    )
    assert multi.status == DecisionStatus.SENSITIVE
    unknown = mapper_factory(make_profile(work_authorization={"requires_sponsorship": None}))
    spons = unknown.map_field(
        field("Do you require sponsorship?", FieldKind.SELECT, options=["Yes", "No"])
    )
    assert spons.status == DecisionStatus.SENSITIVE


def test_answer_memory_policies(mapper_factory, profile: Profile) -> None:  # type: ignore[no-untyped-def]
    answers = [
        {
            "question": "How did you hear about this job?",
            "answer": "Company website",
            "category": "referral_source",
            "policy": AnswerPolicy.AUTO_APPROVED,
        },
        {
            "question": "When can you start?",
            "answer": "Two weeks after offer",
            "category": "start_date",
            "policy": AnswerPolicy.REVIEW_REQUIRED,
        },
        {
            "question": "Anything else we should know?",
            "answer": "x",
            "category": "additional_info",
            "policy": AnswerPolicy.NEVER_AUTOFILL,
        },
    ]
    mapper = mapper_factory(profile, answers=answers)
    assert (
        mapper.map_field(field("How did you hear about this job?")).status == DecisionStatus.FILLED
    )
    assert mapper.map_field(field("When can you start?")).status == DecisionStatus.DRAFT
    never = mapper.map_field(field("Anything else we should know?", FieldKind.TEXTAREA))
    assert never.status == DecisionStatus.NEEDS_REVIEW and never.value is None


def test_stored_answer_must_match_options(mapper_factory, profile: Profile) -> None:  # type: ignore[no-untyped-def]
    answers = [
        {
            "question": "How did you hear about this job?",
            "answer": "A friend",
            "category": "referral_source",
            "policy": AnswerPolicy.AUTO_APPROVED,
        }
    ]
    decision = mapper_factory(profile, answers=answers).map_field(
        field(
            "How did you hear about this job?",
            FieldKind.SELECT,
            options=["LinkedIn", "Company website", "Other"],
        )
    )
    assert decision.status == DecisionStatus.NEEDS_REVIEW


def test_open_ended_without_llm_needs_review(mapper_factory, profile: Profile) -> None:  # type: ignore[no-untyped-def]
    decision = mapper_factory(profile).map_field(field("Why Acme?", FieldKind.TEXTAREA))
    assert decision.status == DecisionStatus.NEEDS_REVIEW


def test_open_ended_with_llm_is_draft_never_approved(mapper_factory, profile: Profile) -> None:  # type: ignore[no-untyped-def]
    provider = FakeProvider(
        [
            {
                "answer": "I have built Python services at Acme Corp.",
                "requires_user_input": False,
                "reason": "work history",
                "evidence": ["Software Engineer at Acme Corp"],
            }
        ]
    )
    decision = mapper_factory(profile, llm=LLMService(provider)).map_field(
        field("Why Acme?", FieldKind.TEXTAREA)
    )
    assert decision.status == DecisionStatus.DRAFT
    assert decision.source == ValueSource.LLM_DRAFT
    assert "Acme Corp" in (decision.value or "")


def test_llm_requires_user_input_is_respected(mapper_factory, profile: Profile) -> None:  # type: ignore[no-untyped-def]
    provider = FakeProvider(
        [{"answer": None, "requires_user_input": True, "reason": "not in profile", "evidence": []}]
    )
    decision = mapper_factory(profile, llm=LLMService(provider)).map_field(
        field("Describe your experience managing a team of 10", FieldKind.TEXTAREA)
    )
    assert decision.status == DecisionStatus.NEEDS_REVIEW
    assert "REQUIRES_USER_INPUT" in decision.reason


def test_llm_never_called_for_sensitive(mapper_factory, profile: Profile) -> None:  # type: ignore[no-untyped-def]
    provider = FakeProvider()
    mapper_factory(profile, llm=LLMService(provider)).map_field(
        field("What are your salary expectations?", FieldKind.TEXTAREA)
    )
    assert provider.requests == []


def test_unchecked_attestation_checkbox(mapper_factory, profile: Profile) -> None:  # type: ignore[no-untyped-def]
    decision = mapper_factory(profile).map_field(
        field("I acknowledge the privacy policy", FieldKind.CHECKBOX)
    )
    assert decision.status == DecisionStatus.SENSITIVE and not decision.will_fill


def test_relocation_from_explicit_profile(mapper_factory, profile: Profile) -> None:  # type: ignore[no-untyped-def]
    decision = mapper_factory(profile).map_field(
        field("Are you willing to relocate?", FieldKind.RADIO, options=["Yes", "No"])
    )
    assert decision.value == "No" and decision.status == DecisionStatus.FILLED


def test_match_option() -> None:
    assert match_option("yes", ["Yes", "No"]) == "Yes"
    assert (
        match_option("United States", ["United States Minor Outlying Islands", "United States +1"])
        == "United States +1"
    )
    assert match_option("3", ["0-1 years", "1-3 years", "3-5 years", "5+ years"]) in (
        "1-3 years",
        "3-5 years",
    )
    assert match_option("7", ["0-2", "3-5", "6+"]) == "6+"
    assert match_option("Blue", ["Red", "Green"]) is None
    assert yes_no_options(["Select...", "Yes", "No"]) == ("Yes", "No")
    assert yes_no_options(["Yes", "No", "Decline"]) is None
