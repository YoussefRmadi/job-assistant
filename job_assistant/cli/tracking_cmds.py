"""`applications` and `answers` command groups."""

from __future__ import annotations

import typer
from rich.markup import escape
from rich.table import Table

from job_assistant.answers.classifier import (
    CATEGORY_REUSABLE,
    QuestionCategory,
    classify_question,
    is_sensitive,
)
from job_assistant.application.service import ApplicationService
from job_assistant.application.state import transition
from job_assistant.cli.context import console, get_ctx
from job_assistant.database.repositories import (
    AnswerRepository,
    ApplicationRepository,
    JobRepository,
)
from job_assistant.errors import NotFoundError
from job_assistant.models.enums import AnswerPolicy, JobStatus

applications_app = typer.Typer(help="Track applications.", no_args_is_help=True)
answers_app = typer.Typer(help="Manage reusable screening answers.", no_args_is_help=True)


# --- applications ------------------------------------------------------------------
@applications_app.command("list")
def applications_list(
    status: list[JobStatus] = typer.Option([], "--status", "-s"),
) -> None:
    """List applications (prepared, ready for review, applied, ...)."""
    with get_ctx().db.session() as session:
        rows = ApplicationRepository(session).list(status or None)
        table = Table(
            "Job",
            "Status",
            "Company",
            "Role",
            "Prepared",
            "Applied",
            "Resume",
            "Cover letter",
            "Answers",
        )
        for app in rows:
            job = app.job
            table.add_row(
                str(job.id),
                job.status.value,
                escape(job.company.name),
                escape(job.title),
                f"{app.prepared_at:%Y-%m-%d}" if app.prepared_at else "",
                f"{app.applied_at:%Y-%m-%d}" if app.applied_at else "",
                f"v{app.resume.version}" if app.resume else "",
                f"v{app.cover_letter.version}" if app.cover_letter else "",
                str(len(app.answers)),
            )
        console.print(table)


@applications_app.command("show")
def applications_show(job_id: int) -> None:
    """Show the recorded application for a job, including every answer used."""
    with get_ctx().db.session() as session:
        app = ApplicationRepository(session).for_job(job_id)
        if app is None:
            raise NotFoundError(f"No application recorded for job {job_id}.")
        job = app.job
        console.rule(f"{escape(job.title)} @ {escape(job.company.name)} — {job.status.value}")
        console.print(f"URL: {app.application_url or job.application_url}")
        console.print(
            f"Discovered: {job.discovered_at:%Y-%m-%d}   Prepared: "
            f"{app.prepared_at or '—'}   Applied: {app.applied_at or '—'}"
        )
        console.print(
            f"Resume: {('v' + str(app.resume.version)) if app.resume else '—'}   "
            f"Cover letter: "
            f"{app.cover_letter.file_path if app.cover_letter else '—'}"
        )
        if app.notes:
            console.print(f"Notes: {escape(app.notes)}")
        table = Table("Field", "Category", "Status", "Source", "Value")
        for a in app.answers:
            value = (a.value or "")[:80]
            table.add_row(escape(a.label[:60]), a.category, a.status, a.source, escape(value))
        console.print(table)
        events = Table("When", "From", "To", "Note", title="History")
        for e in job.status_events:
            events.add_row(
                f"{e.at:%Y-%m-%d %H:%M}",
                e.from_status.value if e.from_status else "",
                e.to_status.value,
                escape(e.note or ""),
            )
        console.print(events)


@applications_app.command("mark-applied")
def applications_mark_applied(job_id: int, note: str | None = typer.Option(None)) -> None:
    """Record that you submitted an application yourself."""
    ctx = get_ctx()
    ApplicationService(ctx.settings, ctx.db, ctx.profile).mark_applied(job_id, note)
    console.print(f"[green]✓[/] Job {job_id} marked as applied.")


@applications_app.command("status")
def applications_status(
    job_id: int, status: JobStatus, note: str | None = typer.Option(None)
) -> None:
    """Update status (e.g. interviewing, rejected, offer, withdrawn)."""
    with get_ctx().db.session() as session:
        jobs = JobRepository(session)
        row = jobs.get(job_id)
        old = row.status
        transition(jobs, row, status, note)
        if status == JobStatus.APPLIED:
            from job_assistant.database.base import utcnow

            ApplicationRepository(session).get_or_create(job_id).applied_at = utcnow()
        console.print(f"[green]✓[/] Job {job_id}: {old.value} → {status.value}")


@applications_app.command("note")
def applications_note(job_id: int, text: str) -> None:
    """Append a note to an application."""
    with get_ctx().db.session() as session:
        JobRepository(session).get(job_id)
        app = ApplicationRepository(session).get_or_create(job_id)
        app.notes = "\n".join(filter(None, [app.notes, text]))
        console.print("[green]✓[/] Note saved.")


# --- answers ------------------------------------------------------------------------
@answers_app.command("list")
def answers_list(category: str | None = typer.Option(None)) -> None:
    """List saved answers."""
    with get_ctx().db.session() as session:
        rows = AnswerRepository(session).list(category)
        table = Table("ID", "Category", "Policy", "Reuse", "Question", "Answer", "Used")
        for r in rows:
            table.add_row(
                str(r.id),
                r.category,
                r.policy.value,
                "category" if r.reuse_for_category else "question",
                escape(r.question[:50]),
                escape(r.answer[:50]),
                str(r.times_used),
            )
        console.print(table)


@answers_app.command("add")
def answers_add(
    question: str = typer.Option(..., prompt=True, help="Question text as it appears on forms."),
    answer: str = typer.Option(
        ..., prompt=True, help="Your answer (for dropdowns, the exact option text)."
    ),
    category: QuestionCategory | None = typer.Option(None, help="Defaults to auto-detected."),
    policy: AnswerPolicy = typer.Option(
        AnswerPolicy.REVIEW_REQUIRED, help="auto_approved | review_required | never_autofill"
    ),
    reuse_for_category: bool = typer.Option(
        False,
        "--reuse-for-category",
        help="Offer this answer for any question in the same category.",
    ),
) -> None:
    """Save (or update) a reusable answer that you have approved."""
    detected = category or classify_question(question)
    if reuse_for_category and detected not in CATEGORY_REUSABLE:
        console.print(
            f"[yellow]Category '{detected.value}' is question-specific; "
            "--reuse-for-category ignored.[/]"
        )
        reuse_for_category = False
    with get_ctx().db.session() as session:
        row = AnswerRepository(session).add(
            question=question,
            answer=answer,
            category=detected.value,
            policy=policy,
            reuse_for_category=reuse_for_category,
        )
        console.print(
            f"[green]✓[/] Saved answer {row.id} " + escape(f"[{detected.value}, {policy.value}]")
        )
    if is_sensitive(detected) and policy == AnswerPolicy.AUTO_APPROVED:
        console.print(
            "[yellow]Note:[/] this is a sensitive category; it will be filled "
            "automatically and listed in every review summary."
        )


@answers_app.command("set-policy")
def answers_set_policy(answer_id: int, policy: AnswerPolicy) -> None:
    """Change how a saved answer may be used."""
    with get_ctx().db.session() as session:
        row = AnswerRepository(session).get(answer_id)
        row.policy = policy
        console.print(f"[green]✓[/] Answer {answer_id} is now {policy.value}.")


@answers_app.command("delete")
def answers_delete(answer_id: int) -> None:
    """Delete a saved answer."""
    with get_ctx().db.session() as session:
        AnswerRepository(session).delete(answer_id)
        console.print(f"[green]✓[/] Deleted answer {answer_id}.")


@answers_app.command("classify")
def answers_classify(question: str) -> None:
    """Show how a question would be classified (debugging helper)."""
    category = classify_question(question)
    flag = " [red](sensitive)[/]" if is_sensitive(category) else ""
    console.print(f"{category.value}{flag}")


@answers_app.command("categories")
def answers_categories() -> None:
    """List question categories."""
    for category in QuestionCategory:
        tags = []
        if is_sensitive(category):
            tags.append("sensitive")
        if category in CATEGORY_REUSABLE:
            tags.append("category-reusable")
        console.print(f"{category.value:24} {', '.join(tags)}")
