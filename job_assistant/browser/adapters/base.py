"""Application adapter interface and the shared implementation.

Site adapters override only what differs per ATS: URL matching, how to reach the form,
where the form lives, and known field-id -> category hints.
"""

from __future__ import annotations

import contextlib
from abc import ABC, abstractmethod
from typing import ClassVar

from playwright.sync_api import Locator, Page

from job_assistant.browser.controls import fill_decision, read_combobox_options
from job_assistant.browser.inspector import inspect_form, read_values, visible_errors
from job_assistant.browser.overlay import highlight_fields, show_banner
from job_assistant.browser.submission import mark_submit_controls
from job_assistant.errors import FormInspectionError, SubmissionBlockedError
from job_assistant.models.forms import (
    DecisionStatus,
    FieldDecision,
    FieldKind,
    FillOutcome,
    FormField,
    ValidationIssue,
    ValidationReport,
)
from job_assistant.utils.logging import get_logger
from job_assistant.utils.text import normalize_text

log = get_logger(__name__)


class ApplicationAdapter(ABC):
    name: ClassVar[str]
    #: CSS selectors (tried in order) for the application form container.
    form_selectors: ClassVar[list[str]] = ["form"]
    #: element id or name -> QuestionCategory value
    field_hints: ClassVar[dict[str, str]] = {}

    def __init__(self, timeout_ms: int = 15000) -> None:
        self.timeout_ms = timeout_ms

    # --- to implement / override ----------------------------------------------
    @classmethod
    @abstractmethod
    def can_handle(cls, url: str) -> bool:
        """True if this adapter supports the application URL."""

    def application_url(self, url: str) -> str:
        """Normalize a posting URL to the page that contains the form."""
        return url

    def open(self, page: Page, url: str) -> None:
        target = self.application_url(url)
        log.info("application_open", adapter=self.name)
        page.goto(target, wait_until="domcontentloaded")
        try:
            page.wait_for_load_state("networkidle", timeout=self.timeout_ms)
        except Exception:
            log.debug("networkidle_timeout", adapter=self.name)

    def form_root(self, page: Page) -> Locator:
        # One combined wait, then pick the most specific selector that matched.
        try:
            page.locator(", ".join(self.form_selectors)).first.wait_for(
                state="attached", timeout=self.timeout_ms
            )
        except Exception:
            log.warning("form_not_found", adapter=self.name, selectors=self.form_selectors)
        for selector in self.form_selectors:
            candidate = page.locator(selector)
            if candidate.count() >= 1:
                log.debug("form_selector_hit", adapter=self.name, selector=selector)
                return self._largest(candidate)
            log.debug("form_selector_miss", adapter=self.name, selector=selector)
        raise FormInspectionError(
            f"No application form found on this page ({self.name} adapter).",
            hint="Make sure the URL opens the application form itself. You can override it "
            "with `apply JOB_ID --url <form url>`.",
        )

    # --- shared workflow -------------------------------------------------------
    @staticmethod
    def _largest(candidates: Locator) -> Locator:
        best, best_count = candidates.first, -1
        for idx in range(candidates.count()):
            node = candidates.nth(idx)
            count = node.locator("input, select, textarea").count()
            if count > best_count:
                best, best_count = node, count
        return best

    def inspect_application(self, page: Page) -> list[FormField]:
        root = self.form_root(page)
        fields = inspect_form(root, self.field_hints)
        if not fields:
            raise FormInspectionError("The application form has no fillable fields.")
        for idx, field in enumerate(fields):
            if field.kind == FieldKind.COMBOBOX and not field.options:
                try:
                    options = read_combobox_options(page, root, field)
                except Exception as exc:
                    log.debug(
                        "combobox_options_failed",
                        key=field.key,
                        label=field.label,
                        error=type(exc).__name__,
                    )
                    continue
                fields[idx] = field.model_copy(update={"options": options})
                log.debug("combobox_options", key=field.key, count=len(options))
        return fields

    def fill_application(self, page: Page, decisions: list[FieldDecision]) -> list[FillOutcome]:
        root = self.form_root(page)
        outcomes: list[FillOutcome] = []
        # Uploads first: some ATSs (Lever) parse the resume and prefill other fields,
        # which our profile values should then override.
        ordered = sorted(decisions, key=lambda d: d.field.kind != FieldKind.FILE)
        for decision in ordered:
            if not decision.will_fill:
                continue
            field = decision.field
            try:
                strategy = fill_decision(page, root, decision, timeout_ms=self.timeout_ms)
                outcomes.append(
                    FillOutcome(key=field.key, label=field.label, success=True, strategy=strategy)
                )
                log.debug(
                    "field_filled",
                    key=field.key,
                    label=field.label,
                    kind=field.kind,
                    strategy=strategy,
                    category=decision.category,
                )
                if field.kind == FieldKind.FILE:
                    self.after_upload(page)
            except SubmissionBlockedError:
                raise
            except Exception as exc:
                log.warning(
                    "field_fill_failed",
                    key=field.key,
                    label=field.label,
                    kind=field.kind,
                    category=decision.category,
                    error=type(exc).__name__,
                    detail=str(exc).splitlines()[0][:200],
                )
                outcomes.append(
                    FillOutcome(
                        key=field.key,
                        label=field.label,
                        success=False,
                        error=str(exc).splitlines()[0][:200],
                    )
                )
        return outcomes

    def after_upload(self, page: Page) -> None:  # noqa: B027 - optional hook, no-op by default
        """Hook run after a file upload (e.g. wait for resume parsing)."""

    def validate_application(self, page: Page, decisions: list[FieldDecision]) -> ValidationReport:
        root = self.form_root(page)
        values = read_values(root)
        report = ValidationReport(page_errors=visible_errors(root))
        for decision in decisions:
            field = decision.field
            current = values.get(field.key)
            if decision.will_fill:
                expected = decision.value or ""
                if not current:
                    report.issues.append(
                        ValidationIssue(
                            key=field.key, label=field.label, problem="value did not stick"
                        )
                    )
                elif field.kind in (
                    FieldKind.TEXT,
                    FieldKind.EMAIL,
                    FieldKind.TEL,
                    FieldKind.URL,
                    FieldKind.TEXTAREA,
                ) and (normalize_text(current) != normalize_text(expected)):
                    report.issues.append(
                        ValidationIssue(
                            key=field.key,
                            label=field.label,
                            problem="value differs from what was filled (site may reformat it)",
                        )
                    )
            elif field.required and not current:
                report.issues.append(
                    ValidationIssue(key=field.key, label=field.label, problem="required and empty")
                )
        log.info("form_validated", issues=len(report.issues), page_errors=len(report.page_errors))
        return report

    def prepare_for_review(
        self, page: Page, decisions: list[FieldDecision], outcomes: list[FillOutcome]
    ) -> None:
        root = self.form_root(page)
        highlight_fields(root, decisions, outcomes)
        attention = sum(
            1
            for d in decisions
            if d.status
            in (DecisionStatus.DRAFT, DecisionStatus.NEEDS_REVIEW, DecisionStatus.SENSITIVE)
        ) + sum(1 for o in outcomes if not o.success)
        show_banner(page, attention)
        marked = mark_submit_controls(page, root)
        log.info(
            "ready_for_review",
            adapter=self.name,
            attention=attention,
            submit_controls_marked=marked,
        )
        # Leave the viewport at the top of the form so the user starts reviewing there.
        with contextlib.suppress(Exception):
            root.scroll_into_view_if_needed(timeout=2000)
