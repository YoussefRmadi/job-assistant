"""`job` command group: add, paste, import-board, list, rank, show, status."""

from __future__ import annotations

import sys
from pathlib import Path

import typer
from rich.markup import escape
from rich.table import Table

from job_assistant.application.state import transition
from job_assistant.cli.context import console, get_ctx
from job_assistant.database.repositories import (
    JobRepository,
    ResumeRepository,
    job_to_record,
    requirements_from_row,
)
from job_assistant.errors import LLMError
from job_assistant.extraction.pipeline import build_requirements
from job_assistant.ingestion.service import AddResult, IngestionService
from job_assistant.llm.grounding import Grounding
from job_assistant.models.enums import EmploymentType, JobStatus, RemoteType
from job_assistant.models.job import RawJobPosting
from job_assistant.models.match import MatchResult

job_app = typer.Typer(help="Find, import, rank and inspect jobs.", no_args_is_help=True)


def _ingestion(use_llm: bool) -> IngestionService:
    ctx = get_ctx()
    llm = ctx.llm if use_llm and ctx.llm.available else None
    return IngestionService(ctx.db, ctx.http(), llm)


def _report(result: AddResult) -> None:
    if result.created:
        console.print(
            f"[green]✓[/] Added job [bold]{result.job_id}[/]: "
            f"{escape(result.title)} @ {escape(result.company)}"
        )
    else:
        console.print(
            f"[yellow]=[/] Already stored as job [bold]{result.job_id}[/] "
            f"({result.duplicate_reason}): {escape(result.title)}"
        )


@job_app.command("add")
def job_add(
    url: str = typer.Argument(
        ..., help="Posting URL (Greenhouse, Lever, or a page with schema.org JobPosting data)."
    ),
    company: str | None = typer.Option(None, help="Override the company name."),
    llm: bool = typer.Option(
        True, "--llm/--no-llm", help="Refine extraction with the LLM if one is configured."
    ),
) -> None:
    """Fetch a job posting from a URL and store it (deduplicated)."""
    service = _ingestion(llm)
    try:
        _report(service.add_url(url, company_override=company))
    finally:
        service.http.close()


@job_app.command("paste")
def job_paste(
    title: str = typer.Option(..., help="Job title."),
    company: str = typer.Option(..., help="Company name."),
    url: str | None = typer.Option(None, help="Posting URL (used for dedup and applying)."),
    application_url: str | None = typer.Option(None, help="Application form URL if different."),
    location: str | None = typer.Option(None, help="Job location."),
    file: Path | None = typer.Option(
        None, "--file", "-f", help="Read description from a file (default: stdin)."
    ),
    llm: bool = typer.Option(True, "--llm/--no-llm"),
) -> None:
    """Import a job from pasted text (for sites that can't be fetched automatically)."""
    if file is not None:
        description = file.read_text(encoding="utf-8")
    else:
        if sys.stdin.isatty():
            console.print("Paste the job description, then press Ctrl-D (Ctrl-Z Enter on Windows):")
        description = sys.stdin.read()
    service = _ingestion(llm)
    try:
        _report(
            service.add_text(
                title=title,
                company=company,
                description=description,
                url=url,
                application_url=application_url,
                location=location,
            )
        )
    finally:
        service.http.close()


@job_app.command("import-board")
def job_import_board(
    kind: str = typer.Argument(..., help="Board type: greenhouse | lever"),
    board: str = typer.Argument(
        ..., help="Board token / company slug (e.g. 'acme' in job-boards.greenhouse.io/acme)."
    ),
    keyword: list[str] = typer.Option(
        [], "--keyword", "-k", help="Only titles containing this (repeatable)."
    ),
    use_profile_titles: bool = typer.Option(
        True,
        "--profile-titles/--all-titles",
        help="Filter by your desired titles when no --keyword is given.",
    ),
    limit: int | None = typer.Option(None, help="Maximum postings to import."),
    llm: bool = typer.Option(
        False, "--llm/--no-llm", help="LLM extraction (off by default for bulk imports)."
    ),
) -> None:
    """Import matching postings from a public Greenhouse/Lever board."""
    keywords = list(keyword)
    if not keywords and use_profile_titles:
        keywords = get_ctx().profile.preferences.desired_titles
    service = _ingestion(llm)
    try:
        results = service.import_board(kind, board, title_keywords=keywords, limit=limit)
    finally:
        service.http.close()
    created = [r for r in results if r.created]
    for result in results:
        _report(result)
    console.print(f"\nImported {len(created)} new, {len(results) - len(created)} already known.")


@job_app.command("list")
def job_list(
    status: list[JobStatus] = typer.Option([], "--status", "-s", help="Filter by status."),
    min_score: float | None = typer.Option(None, help="Minimum fit score."),
    by_score: bool = typer.Option(False, "--by-score", help="Sort by fit score."),
    limit: int | None = typer.Option(None),
) -> None:
    """List stored jobs."""
    with get_ctx().db.session() as session:
        rows = JobRepository(session).list(
            statuses=status or None, min_score=min_score, order_by_score=by_score, limit=limit
        )
        table = Table("ID", "Fit", "Title", "Company", "Location", "Status", "Source")
        for r in rows:
            fit = f"{r.fit_score:.0f}" if r.fit_score is not None else "—"
            table.add_row(
                str(r.id),
                fit,
                escape(r.title),
                escape(r.company.name),
                escape(r.location or ""),
                r.status.value,
                r.source.value,
            )
        console.print(table)
        if not rows:
            console.print("[dim]No jobs yet. Add one with `job-assistant job add <url>`.[/]")


@job_app.command("rank")
def job_rank(
    rescore: bool = typer.Option(False, "--rescore", help="Re-score jobs already scored."),
    explain_llm: int = typer.Option(
        0, "--explain-llm", help="Write LLM narratives for the top N jobs."
    ),
    limit: int = typer.Option(20, help="Rows to display."),
    include_closed: bool = typer.Option(False, "--all", help="Include skipped/applied jobs."),
) -> None:
    """Score and rank jobs against your profile and active resume."""
    ctx = get_ctx()
    profile = ctx.profile
    open_statuses = [
        JobStatus.DISCOVERED,
        JobStatus.REVIEWING,
        JobStatus.PREPARED,
        JobStatus.READY_FOR_REVIEW,
    ]
    with ctx.db.session() as session:
        jobs = JobRepository(session)
        resume = ResumeRepository(session).active()
        resume_skills = resume.structured.get("skills", []) if resume else []
        rows = jobs.list(statuses=None if include_closed else open_statuses)
        scored = 0
        for row in rows:
            if row.fit_score is not None and not rescore:
                continue
            result = ctx.engine.score(profile, job_to_record(row), resume_skills)
            jobs.set_score(row, result.score, result.model_dump())
            scored += 1
        session.flush()
        ranked = sorted(rows, key=lambda r: -(r.fit_score or 0))
        if explain_llm:
            if not ctx.llm.available:
                console.print("[yellow]--explain-llm ignored: no LLM configured.[/]")
            else:
                for row in ranked[:explain_llm]:
                    match = MatchResult.model_validate(row.fit_explanation)
                    try:
                        match.narrative = ctx.llm.explain_fit(
                            Grounding(profile, resume.text if resume else None, job_to_record(row)),
                            match,
                        )
                    except LLMError as exc:
                        console.print(f"[yellow]LLM explanation failed for job {row.id}: {exc}[/]")
                        continue
                    jobs.set_score(row, match.score, match.model_dump())

        table = Table("Rank", "ID", "Fit", "Title", "Company", "Top strengths", "Top gaps")
        for idx, row in enumerate(ranked[:limit], start=1):
            match = MatchResult.model_validate(row.fit_explanation)
            table.add_row(
                str(idx),
                str(row.id),
                f"{match.score}",
                escape(row.title),
                escape(row.company.name),
                escape("; ".join(match.strengths[:2])),
                escape("; ".join((match.caps + match.gaps)[:2])),
            )
        console.print(table)
        console.print(f"[dim]Scored {scored} job(s). `job show ID` for the full explanation.[/]")


@job_app.command("show")
def job_show(job_id: int) -> None:
    """Show a job with extracted requirements and the fit explanation."""
    ctx = get_ctx()
    with ctx.db.session() as session:
        jobs = JobRepository(session)
        row = jobs.get(job_id)
        record = job_to_record(row)
        if row.fit_explanation is None:
            resume = ResumeRepository(session).active()
            result = ctx.engine.score(
                ctx.profile, record, resume.structured.get("skills", []) if resume else []
            )
            jobs.set_score(row, result.score, result.model_dump())
        match = MatchResult.model_validate(row.fit_explanation)
        req = record.requirements
        console.rule(f"[bold]{escape(record.title)}[/] @ {escape(record.company)}  (job {job_id})")
        info = Table(show_header=False, box=None)
        info.add_column(style="bold")
        info.add_column()
        for label, value in (
            ("Status", record.status.value),
            ("Location", record.location),
            ("Work mode", req.remote_type.value),
            ("Employment", req.employment_type.value),
            ("Salary", req.salary.display() if req.salary else None),
            ("Posting URL", record.posting_url),
            ("Application URL", record.application_url),
            ("Source", record.source.value),
            ("Discovered", f"{record.discovered_at:%Y-%m-%d}"),
            ("Required skills", ", ".join(req.required_skills)),
            ("Preferred skills", ", ".join(req.preferred_skills)),
            (
                "Experience",
                f"{req.min_years_experience:g}+ years"
                if req.min_years_experience is not None
                else None,
            ),
            ("Education", req.education_level.value if req.education_level else None),
            ("Extraction", req.extraction_method),
        ):
            info.add_row(label, escape(str(value)) if value else "[dim]not stated[/]")
        console.print(info)
        console.print()
        console.print(escape(match.format_text()))
        breakdown = Table("Component", "Weight", "Score", title="Score breakdown")
        for c in match.components:
            shown = f"{c.score * 100:.0f}%" if c.score is not None else "n/a"
            breakdown.add_row(c.name, f"{c.weight:g}", shown)
        console.print(breakdown)


@job_app.command("status")
def job_status(
    job_id: int, status: JobStatus, note: str | None = typer.Option(None, help="Optional note.")
) -> None:
    """Change a job's status (validated by the state machine)."""
    with get_ctx().db.session() as session:
        jobs = JobRepository(session)
        row = jobs.get(job_id)
        old = row.status
        transition(jobs, row, status, note)
        console.print(f"[green]✓[/] Job {job_id}: {old.value} → {status.value}")


@job_app.command("skip")
def job_skip(job_id: int, note: str | None = typer.Option(None)) -> None:
    """Mark a job as skipped."""
    job_status(job_id, JobStatus.SKIPPED, note)


@job_app.command("reextract")
def job_reextract(job_id: int, llm: bool = typer.Option(True, "--llm/--no-llm")) -> None:
    """Re-run requirement extraction for a stored job (clears its score)."""
    ctx = get_ctx()
    service = ctx.llm if llm and ctx.llm.available else None
    with ctx.db.session() as session:
        jobs = JobRepository(session)
        row = jobs.get(job_id)
        raw = RawJobPosting(
            title=row.title,
            company=row.company.name,
            description=row.description,
            location=row.location,
            source=row.source,
        )
        old = requirements_from_row(row)
        new = build_requirements(raw, service)
        # Keep structured facts that came from the source API rather than the text.
        keep: dict[str, object] = {}
        if new.salary is None and old.salary is not None:
            keep["salary"] = old.salary
        if new.remote_type == RemoteType.UNKNOWN:
            keep["remote_type"] = old.remote_type
        if new.employment_type == EmploymentType.UNKNOWN:
            keep["employment_type"] = old.employment_type
        jobs.set_requirements(row, new.model_copy(update=keep))
        row.fit_score = None
        row.fit_explanation = None
        console.print(
            f"[green]✓[/] Re-extracted job {job_id} ({row.extraction_method}). "
            "Run `job rank` to re-score."
        )
