"""Browser automation against local HTML fixtures (offline headless Chromium).

Skipped automatically when Playwright's Chromium is not installed.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from job_assistant.answers.memory import AnswerMemory
from job_assistant.application.field_mapping import FieldMapper, MaterialPaths
from job_assistant.browser.adapters.base import ApplicationAdapter
from job_assistant.browser.adapters.greenhouse import GreenhouseAdapter
from job_assistant.browser.adapters.lever import LeverAdapter
from job_assistant.browser.adapters.registry import adapter_for
from job_assistant.browser.session import BrowserSession
from job_assistant.browser.submission import SubmissionLock, assert_not_submit_control
from job_assistant.database.base import Database
from job_assistant.database.repositories import (
    AnswerRepository,
)
from job_assistant.errors import BrowserError, SubmissionBlockedError
from job_assistant.models.enums import AnswerPolicy
from job_assistant.models.forms import DecisionStatus, FieldDecision, FieldKind
from job_assistant.models.profile import Profile
from tests.conftest import FIXTURES

pytestmark = pytest.mark.browser

GREENHOUSE = (FIXTURES / "greenhouse_form.html").as_uri()
LEVER = (FIXTURES / "lever_form.html").as_uri()


@pytest.fixture(scope="module")
def session() -> Iterator[BrowserSession]:
    try:
        browser = BrowserSession(headless=True, timeout_ms=5000).__enter__()
    except BrowserError as exc:
        pytest.skip(f"Chromium not available: {exc}")
    yield browser
    browser.close()


@pytest.fixture
def page(session: BrowserSession) -> Iterator[Page]:
    assert session.context is not None
    p = session.context.new_page()
    yield p
    p.close()


@pytest.fixture
def resume_file(tmp_path: Path) -> Path:
    path = tmp_path / "resume.pdf"
    path.write_bytes(b"%PDF-1.4\n% test resume\n")
    return path


def _mapper(
    db: Database, profile: Profile, resume: Path, answers: list[dict] | None = None
) -> FieldMapper:  # type: ignore[type-arg]
    with db.session() as s:
        for a in answers or []:
            AnswerRepository(s).add(**a)
    with db.session() as s:
        memory = AnswerMemory(AnswerRepository(s))
    return FieldMapper(profile, memory, MaterialPaths(resume=resume))


def _run(
    adapter: ApplicationAdapter, page: Page, mapper: FieldMapper
) -> tuple[list[FieldDecision], dict[str, FieldDecision]]:
    with SubmissionLock(page):
        fields = adapter.inspect_application(page)
        decisions = mapper.map_fields(fields)
        outcomes = adapter.fill_application(page, decisions)
        adapter.validate_application(page, decisions)
    adapter.prepare_for_review(page, decisions, outcomes)
    failures = [o for o in outcomes if not o.success]
    assert failures == [], failures
    return decisions, {d.field.key: d for d in decisions}


def test_adapter_registry() -> None:
    assert adapter_for("https://job-boards.greenhouse.io/acme/jobs/1").name == "greenhouse"
    assert adapter_for("https://jobs.lever.co/acme/abc").name == "lever"
    assert adapter_for("https://careers.example.com/apply/1").name == "generic"
    lever = LeverAdapter()
    assert (
        lever.application_url("https://jobs.lever.co/acme/abc")
        == "https://jobs.lever.co/acme/abc/apply"
    )
    assert (
        GreenhouseAdapter().application_url(
            "https://boards.greenhouse.io/embed/job_app?for=acme&token=12"
        )
        == "https://job-boards.greenhouse.io/acme/jobs/12"
    )


def test_greenhouse_inspection(page: Page) -> None:
    page.goto(GREENHOUSE)
    fields = {f.key: f for f in GreenhouseAdapter(timeout_ms=3000).inspect_application(page)}
    # react-select's hidden validation inputs are not reported as questions
    assert not any(k.startswith("ja-") for k in fields)
    assert fields["resume"].kind == FieldKind.FILE and fields["resume"].required
    sponsorship = fields["question_102"]
    assert sponsorship.kind == FieldKind.COMBOBOX
    assert sponsorship.options == ["Yes", "No"]  # discovered by opening the dropdown
    assert sponsorship.required
    assert fields["veteran_status"].options == [
        "I am not a protected veteran",
        "I identify as a protected veteran",
    ]
    assert fields["privacy"].kind == FieldKind.CHECKBOX
    # opening dropdowns for inspection must not select anything
    assert page.locator(".select__single-value").count() == 0


def test_greenhouse_fill_flags_sensitive_and_never_submits(
    page: Page, db: Database, profile: Profile, resume_file: Path
) -> None:
    page.goto(GREENHOUSE)
    mapper = _mapper(
        db,
        profile,
        resume_file,
        answers=[
            {
                "question": "How did you hear about this job?",
                "answer": "Company website",
                "category": "referral_source",
                "policy": AnswerPolicy.AUTO_APPROVED,
            }
        ],
    )
    _, by_key = _run(GreenhouseAdapter(timeout_ms=3000), page, mapper)

    assert page.input_value("#first_name") == "Test"
    assert page.input_value("#last_name") == "Person"
    assert page.input_value("#email") == "test.person@example.com"
    assert page.input_value("#question_101") == "https://www.linkedin.com/in/test-person"
    assert page.input_value("#question_106") == "Company website"
    assert page.eval_on_selector("#resume", "el => el.files[0].name") == "resume.pdf"
    values = page.locator(".select__single-value").all_inner_texts()
    assert values == ["No", "Yes"]  # sponsorship, authorization — from explicit profile facts

    # Sensitive / unanswerable questions are left alone and flagged.
    assert page.input_value("#question_105") == ""  # salary
    assert not page.is_checked("#privacy")  # attestation
    assert page.eval_on_selector("#veteran_status", "el => el.value") == ""
    assert by_key["question_105"].status == DecisionStatus.SENSITIVE
    assert by_key["privacy"].status == DecisionStatus.SENSITIVE
    assert by_key["gender"].status == DecisionStatus.SENSITIVE
    assert by_key["question_104"].status == DecisionStatus.NEEDS_REVIEW  # "Why Example Co?"

    # Review aids present, and the form was never submitted.
    assert page.locator("#job-assistant-banner").count() == 1
    assert "dashed" in page.eval_on_selector("#submit_app", "el => el.style.outline")
    assert not page.evaluate("() => !!window.__submitted")
    assert page.title() != "SUBMITTED"


def test_submission_lock_blocks_automatic_submission(page: Page) -> None:
    page.goto(GREENHOUSE)
    with SubmissionLock(page) as lock:
        page.evaluate("() => document.querySelector('form').requestSubmit()")
        page.evaluate("() => document.querySelector('form').submit()")
        page.click("#submit_app")
        assert not page.evaluate("() => !!window.__submitted")
    assert lock.blocked_attempts >= 3
    assert page.evaluate("() => window.__jaLock") is False  # released for the human


def test_controls_refuse_to_touch_submit_buttons(page: Page) -> None:
    page.goto(GREENHOUSE)
    with pytest.raises(SubmissionBlockedError):
        assert_not_submit_control(page.locator("#submit_app"))
    assert_not_submit_control(page.locator("#first_name"))


def test_lever_fill(page: Page, db: Database, profile: Profile, resume_file: Path) -> None:
    page.goto(LEVER)
    _, by_key = _run(LeverAdapter(timeout_ms=3000), page, _mapper(db, profile, resume_file))
    assert page.input_value("input[name=name]") == "Test Person"
    assert page.input_value("input[name=email]") == "test.person@example.com"
    assert page.input_value("input[name=org]") == "Acme Corp"
    assert page.input_value("input[name='urls[GitHub]']") == "https://github.com/test-person"
    assert page.eval_on_selector("input[name=resume]", "el => el.files.length") == 1
    # relocation answered from the explicit profile preference (willing_to_relocate=false)
    assert page.is_checked("input[name='cards[abc][field0]'][value=No]")
    relocation = by_key["cards[abc][field0]"]
    assert relocation.field.label == "Are you willing to relocate?"
    # criminal history never auto-answered
    assert not page.is_checked("input[name='cards[abc][field1]'][value=No]")
    assert not page.is_checked("input[name='cards[abc][field1]'][value=Yes]")
    assert by_key["cards[abc][field1]"].status == DecisionStatus.SENSITIVE
    assert page.eval_on_selector("select[name='eeo[gender]']", "el => el.value") == ""
    assert not page.evaluate("() => !!window.__submitted")
