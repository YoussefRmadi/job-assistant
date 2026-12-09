"""Review summary rendering and log redaction."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from rich.console import Console

from job_assistant.application.review import ReviewSummary, render_summary
from job_assistant.models.forms import (
    DecisionStatus,
    FieldDecision,
    FieldKind,
    FillOutcome,
    FormField,
    ValidationReport,
    ValueSource,
)
from job_assistant.utils import logging as ja_logging
from job_assistant.utils.logging import redact


def _decision(label: str, status: DecisionStatus, value: str | None = None) -> FieldDecision:
    return FieldDecision(
        field=FormField(key=label, label=label, kind=FieldKind.TEXT, required=True),
        category="other",
        status=status,
        source=ValueSource.PROFILE if value else ValueSource.NONE,
        value=value,
        reason="because",
    )


def test_review_summary_sections_and_escaping() -> None:
    summary = ReviewSummary(
        job_id=1,
        company="Acme [bold]Corp[/bold]",
        role="Engineer",
        fit_score=84,
        application_url="https://acme.example/apply",
        adapter="greenhouse",
        resume="v1 (resume.pdf)",
        cover_letter=None,
        decisions=[
            _decision("First Name", DecisionStatus.FILLED, "Test"),
            _decision("Question [x]", DecisionStatus.NEEDS_REVIEW),
            _decision("Phone", DecisionStatus.FILLED, "555"),
        ],
        outcomes=[
            FillOutcome(key="First Name", label="First Name", success=True),
            FillOutcome(key="Phone", label="Phone", success=False, error="not found"),
        ],
        validation=ValidationReport(),
    )
    console = Console(record=True, width=160)
    render_summary(summary, console)
    text = console.export_text()
    for expected in (
        "Company:",
        "Role:",
        "Fit score:",
        "84/100",
        "Application URL:",
        "Resume:",
        "Cover letter:",
        "Automatically filled fields (1)",
        "Generated answers — check wording: none",
        "Fields requiring review (2)",
        "FILL FAILED: not found",
        "NOTHING HAS BEEN SUBMITTED",
    ):
        assert expected in text, expected
    assert "Acme [bold]Corp[/bold]" in text  # page text is shown literally, not as markup
    assert "Question [x]" in text


def test_redaction() -> None:
    data = redact(
        {
            "api_key": "sk-ant-abcdefghijk",
            "note": "mail me at a.b@example.com",
            "phone": "call (555) 123-4567",
            "nested": {"cookie": "x"},
        }
    )
    assert data["api_key"] == "[REDACTED]"
    assert "example.com" not in data["note"]
    assert "123-4567" not in data["phone"]
    assert data["nested"]["cookie"] == "[REDACTED]"
    assert "sk-" not in redact("key sk-proj-ABCDEFGHIJKLMNOPQRSTUV used")


def test_file_log_is_json_and_redacted(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(ja_logging, "_CONFIGURED", False)
    root = logging.getLogger("job_assistant")
    old_handlers = root.handlers[:]
    root.handlers.clear()
    try:
        ja_logging.configure_logging(tmp_path, "DEBUG", "CRITICAL")
        log = ja_logging.get_logger("job_assistant.test")
        log.warning(
            "field_fill_failed",
            label="Email",
            detail="value test@example.com",
            authorization="Bearer abc.def",
        )
        for handler in root.handlers:
            handler.flush()
        line = (tmp_path / "job_assistant.log").read_text(encoding="utf-8").strip().splitlines()[-1]
        record = json.loads(line)
        assert record["event"] == "field_fill_failed" and record["label"] == "Email"
        assert "test@example.com" not in line and "abc.def" not in line
    finally:
        for handler in root.handlers:
            handler.close()
        root.handlers[:] = old_handlers
