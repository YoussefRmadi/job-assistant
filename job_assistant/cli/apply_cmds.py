"""`apply` command and the terminal implementation of the review interaction."""

from __future__ import annotations

from collections.abc import Callable

import typer
from rich.prompt import Prompt

from job_assistant.application.review import ReviewSummary, render_summary
from job_assistant.application.service import (
    ApplicationService,
    ApplyOptions,
    UserVerdict,
)
from job_assistant.cli.context import console, get_ctx
from job_assistant.models.enums import AnswerPolicy
from job_assistant.models.forms import FieldDecision


class TerminalReview:
    """Interactive review: print the summary, wait while the user checks the browser."""

    def show_summary(self, summary: ReviewSummary) -> None:
        render_summary(summary, console)

    def wait_for_verdict(
        self, summary: ReviewSummary, submitted_probe: Callable[[], bool]
    ) -> UserVerdict:
        console.print(
            "\nThe browser stays open on the filled form. Review and edit anything there, then "
            "[bold]click Submit yourself[/] if you want to apply.\n"
            "When you're done, come back here:\n"
            "  [bold]a[/] = I submitted the application\n"
            "  [bold]n[/] = not submitted yet (keep as ready_for_review)\n"
            "  [bold]s[/] = skip this job"
        )
        choice = Prompt.ask("Your choice", choices=["a", "n", "s"], default="n")
        if (
            choice == "n"
            and submitted_probe()
            and Prompt.ask(
                "The page looks like a submission confirmation. Mark as applied?",
                choices=["y", "n"],
                default="y",
            )
            == "y"
        ):
            choice = "a"
        return {"a": UserVerdict.APPLIED, "n": UserVerdict.NOT_YET, "s": UserVerdict.SKIP}[choice]

    def choose_answers_to_save(
        self, drafts: list[FieldDecision]
    ) -> list[tuple[FieldDecision, AnswerPolicy]]:
        chosen: list[tuple[FieldDecision, AnswerPolicy]] = []
        console.print(
            "\n[bold]Save LLM-drafted answers to answer memory?[/] (they are never "
            "auto-approved; the text saved is the draft, not your edits in the browser)"
        )
        for draft in drafts:
            console.print(f"\n[bold]{draft.field.label}[/]\n{draft.value}")
            pick = Prompt.ask(
                "Save as: [r]eview_required, [a]uto_approved, or [x] don't save",
                choices=["r", "a", "x"],
                default="x",
            )
            if pick == "r":
                chosen.append((draft, AnswerPolicy.REVIEW_REQUIRED))
            elif pick == "a":
                chosen.append((draft, AnswerPolicy.AUTO_APPROVED))
        return chosen


def apply(
    job_id: int = typer.Argument(..., help="Job ID (see `job list`)."),
    url: str | None = typer.Option(None, help="Override the application form URL."),
    cover_letter: bool = typer.Option(
        False, "--cover-letter", help="Draft a grounded cover letter with the LLM."
    ),
    llm: bool = typer.Option(
        True, "--llm/--no-llm", help="Allow LLM drafts for open-ended questions."
    ),
    headless: bool | None = typer.Option(
        None, "--headless/--headed", help="Default: BROWSER_HEADLESS from .env."
    ),
    persistent: bool | None = typer.Option(
        None, "--persistent/--no-persistent", help="Reuse the persistent browser profile."
    ),
    allow_similar: bool = typer.Option(
        False,
        "--allow-similar",
        help="Allow applying when a same-company/same-title job was already applied to.",
    ),
) -> None:
    """Open the application, autofill it, flag uncertain fields and STOP before submit."""
    ctx = get_ctx()
    llm_service = ctx.llm if llm and ctx.llm.available else None
    service = ApplicationService(ctx.settings, ctx.db, ctx.profile, llm_service, ctx.engine)
    options = ApplyOptions(
        url_override=url,
        cover_letter=cover_letter,
        use_llm=llm,
        headless=headless,
        persistent=persistent,
        allow_similar=allow_similar,
    )
    result = service.apply(job_id, options, TerminalReview())
    messages = {
        UserVerdict.APPLIED: f"[green]✓[/] Job {job_id} recorded as applied.",
        UserVerdict.NOT_YET: f"Job {job_id} is ready_for_review. Re-run `apply {job_id}` or "
        f"`applications mark-applied {job_id}` after submitting.",
        UserVerdict.SKIP: f"Job {job_id} skipped.",
    }
    console.print(messages[result.verdict])
