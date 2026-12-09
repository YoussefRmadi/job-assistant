"""Review summary shown before you submit anything."""

from __future__ import annotations

from dataclasses import dataclass, field

from rich.console import Console, Group
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from job_assistant.models.forms import (
    DecisionStatus,
    FieldDecision,
    FillOutcome,
    ValidationReport,
    ValueSource,
)


@dataclass
class ReviewSummary:
    job_id: int
    company: str
    role: str
    fit_score: float | None
    application_url: str
    adapter: str
    resume: str | None
    cover_letter: str | None
    decisions: list[FieldDecision]
    outcomes: list[FillOutcome]
    validation: ValidationReport
    blocked_submit_attempts: int = 0
    warnings: list[str] = field(default_factory=list)

    @property
    def failed_keys(self) -> set[str]:
        return {o.key for o in self.outcomes if not o.success}

    def auto_filled(self) -> list[FieldDecision]:
        return [
            d
            for d in self.decisions
            if d.status == DecisionStatus.FILLED and d.field.key not in self.failed_keys
        ]

    def generated(self) -> list[FieldDecision]:
        return [
            d
            for d in self.decisions
            if d.status == DecisionStatus.DRAFT and d.field.key not in self.failed_keys
        ]

    def needs_review(self) -> list[FieldDecision]:
        return [
            d
            for d in self.decisions
            if d.status in (DecisionStatus.NEEDS_REVIEW, DecisionStatus.SENSITIVE)
            or d.field.key in self.failed_keys
        ]

    def llm_drafts(self) -> list[FieldDecision]:
        return [
            d
            for d in self.generated()
            if d.source == ValueSource.LLM_DRAFT and d.field.kind.value in ("text", "textarea")
        ]


def _shorten(value: str | None, limit: int = 70) -> str:
    if value is None:
        return "—"
    value = " ".join(value.split())
    return value if len(value) <= limit else value[: limit - 1] + "…"


def render_summary(summary: ReviewSummary, console: Console) -> None:
    header = Table.grid(padding=(0, 2))
    header.add_column(style="bold")
    header.add_column()
    fit = f"{summary.fit_score:.0f}/100" if summary.fit_score is not None else "not scored"
    for label, value in (
        ("Company:", summary.company),
        ("Role:", summary.role),
        ("Fit score:", fit),
        ("Application URL:", summary.application_url),
        ("Adapter:", summary.adapter),
        ("", ""),
        ("Resume:", summary.resume or "NONE — upload manually"),
        ("Cover letter:", summary.cover_letter or "none"),
    ):
        header.add_row(label, escape(value))

    def table(title: str, rows: list[FieldDecision], style: str, show_value: bool) -> object:
        if not rows:
            return Text(f"{title}: none", style=style)
        t = Table(
            title=f"{title} ({len(rows)})",
            title_style=f"bold {style}",
            show_lines=False,
            expand=True,
        )
        t.add_column("Field", ratio=3)
        if show_value:
            t.add_column("Value", ratio=4)
        t.add_column("Why", ratio=4)
        for d in rows:
            # Labels/values come from arbitrary web pages: never interpret them as markup.
            label = escape(d.field.label + (" *" if d.field.required else ""))
            reason = d.reason
            if d.field.key in summary.failed_keys:
                failure = next(o for o in summary.outcomes if o.key == d.field.key)
                reason = f"FILL FAILED: {failure.error}"
            if show_value:
                shown = d.value
                if d.source in (ValueSource.RESUME_FILE, ValueSource.COVER_LETTER_FILE) and shown:
                    shown = shown.replace("\\", "/").rsplit("/", 1)[-1]
                t.add_row(label, escape(_shorten(shown)), escape(_shorten(reason, 90)))
            else:
                t.add_row(label, escape(_shorten(reason, 110)))
        return t

    parts: list[object] = [
        header,
        table("Automatically filled fields", summary.auto_filled(), "green", True),
        table("Generated answers — check wording", summary.generated(), "yellow", True),
        table("Fields requiring review", summary.needs_review(), "red", False),
    ]
    problems = [f"{i.label}: {i.problem}" for i in summary.validation.issues]
    problems += [f"Page shows: {e}" for e in summary.validation.page_errors]
    problems += summary.warnings
    if summary.blocked_submit_attempts:
        problems.append(f"Blocked {summary.blocked_submit_attempts} automatic submit attempt(s).")
    if problems:
        parts.append(Text("Validation notes:", style="bold red"))
        parts.extend(Text(f"  • {p}") for p in problems)
    parts.append(
        Text(
            "\nNOTHING HAS BEEN SUBMITTED. Review every field in the browser, then click Submit "
            "yourself.",
            style="bold",
        )
    )
    console.print(Panel(Group(*parts), title="Application review", border_style="cyan"))  # type: ignore[arg-type]
