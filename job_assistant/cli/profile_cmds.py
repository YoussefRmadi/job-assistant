"""`profile` and `resume` command groups."""

from __future__ import annotations

import json
from pathlib import Path

import typer
from rich.table import Table

from job_assistant.cli.context import console, get_ctx
from job_assistant.database.repositories import ResumeRepository
from job_assistant.errors import ProfileError
from job_assistant.matching.skills import normalize_skills
from job_assistant.models.resume import ResumeData
from job_assistant.resume.importer import import_resume

profile_app = typer.Typer(help="Show and validate your profile.", no_args_is_help=True)
resume_app = typer.Typer(help="Import and manage resume versions.", no_args_is_help=True)


@profile_app.command("show")
def profile_show(as_json: bool = typer.Option(False, "--json", help="Print raw JSON.")) -> None:
    """Show the profile and list important fields that are still unknown."""
    ctx = get_ctx()
    profile = ctx.profile
    if as_json:
        console.print_json(profile.model_dump_json(exclude_none=False))
        return
    table = Table(show_header=False, box=None)
    table.add_column(style="bold")
    table.add_column()
    prefs = profile.preferences
    rows = [
        ("Name", profile.full_name),
        ("Email", profile.email),
        ("Phone", profile.phone),
        ("Location", profile.location.display()),
        ("LinkedIn", profile.links.linkedin),
        ("GitHub", profile.links.github),
        ("Portfolio", profile.links.portfolio),
        ("Years of experience", profile.years_of_experience),
        ("Skills", ", ".join(profile.skills)),
        (
            "Education",
            "; ".join(f"{e.degree or e.level or '?'} — {e.institution}" for e in profile.education),
        ),
        ("Work history", "; ".join(f"{w.title} @ {w.company}" for w in profile.work_history)),
        ("Authorized in", ", ".join(profile.work_authorization.authorized_countries)),
        ("Needs sponsorship", profile.work_authorization.requires_sponsorship),
        ("Desired titles", ", ".join(prefs.desired_titles)),
        ("Excluded titles", ", ".join(prefs.excluded_titles)),
        ("Desired locations", ", ".join(prefs.desired_locations)),
        ("Work mode", ", ".join(p.value for p in prefs.remote_preferences)),
        (
            "Minimum salary",
            f"{prefs.minimum_salary:,} {prefs.salary_currency}"
            if prefs.minimum_salary is not None
            else None,
        ),
        ("Employment types", ", ".join(p.value for p in prefs.employment_types)),
        ("Industries of interest", ", ".join(prefs.industries_of_interest)),
        ("Industries to avoid", ", ".join(prefs.industries_to_avoid)),
    ]
    for label, value in rows:
        shown = str(value) if value not in (None, "") else "[dim]unknown[/]"
        table.add_row(label, shown)
    console.print(table)
    missing = profile.missing_fields()
    if missing:
        console.print("\n[yellow]Unknown (will be asked, never guessed):[/] " + ", ".join(missing))
    console.print(f"\n[dim]{ctx.settings.profile_path}[/]")


@profile_app.command("validate")
def profile_validate() -> None:
    """Validate data/profile.json."""
    profile = get_ctx().profile
    console.print(f"[green]✓[/] Profile is valid ({len(profile.missing_fields())} unknown fields).")


@resume_app.command("import")
def resume_import(
    path: Path = typer.Argument(..., help="Resume file (.pdf, .txt or .md)."),
    label: str | None = typer.Option(None, help="Optional label for this version."),
) -> None:
    """Import a resume: the original is preserved and becomes the active version."""
    ctx = get_ctx()
    result = import_resume(path, db=ctx.db, resumes_dir=ctx.settings.resumes_dir, label=label)
    verb = "Re-activated existing" if result.already_imported else "Imported"
    console.print(f"[green]✓[/] {verb} resume v{result.version} → {result.stored_path}")
    data = result.data
    console.print(f"  Sections: {', '.join(s.heading for s in data.sections) or 'none'}")
    console.print(f"  Skills detected: {', '.join(data.skills) or 'none'}")
    try:
        profile_skills = normalize_skills(ctx.profile.skills)
    except ProfileError:
        profile_skills = set()
    new = [s for s in data.skills if s not in profile_skills]
    if new:
        console.print(
            f"  [dim]On resume but not in profile.skills (used for matching): {', '.join(new)}[/]"
        )
    for note in data.unknown:
        console.print(f"  [yellow]![/] {note}")


@resume_app.command("list")
def resume_list() -> None:
    """List imported resume versions."""
    with get_ctx().db.session() as session:
        rows = ResumeRepository(session).list()
        table = Table("ID", "Version", "Active", "File", "Label", "Imported")
        for r in rows:
            table.add_row(
                str(r.id),
                f"v{r.version}",
                "✓" if r.is_active else "",
                r.original_filename,
                r.label or "",
                f"{r.imported_at:%Y-%m-%d}",
            )
        console.print(table)


@resume_app.command("show")
def resume_show(resume_id: int | None = typer.Argument(None, help="Defaults to active.")) -> None:
    """Show the structured data extracted from a resume."""
    with get_ctx().db.session() as session:
        repo = ResumeRepository(session)
        row = repo.get(resume_id) if resume_id else repo.active()
        if row is None:
            console.print("[yellow]No resume imported yet.[/]")
            raise typer.Exit(1)
        data = ResumeData.model_validate(row.structured)
        console.print(f"[bold]Resume v{row.version}[/] ({row.original_filename})")
        console.print(json.dumps(data.model_dump(), indent=2))


@resume_app.command("activate")
def resume_activate(resume_id: int) -> None:
    """Make a resume version the one used for applications."""
    with get_ctx().db.session() as session:
        row = ResumeRepository(session).activate(resume_id)
        console.print(f"[green]✓[/] Resume v{row.version} is now active.")
