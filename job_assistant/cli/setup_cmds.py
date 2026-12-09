"""`init` and `llm check` commands."""

from __future__ import annotations

import shutil
from pathlib import Path

import typer

from job_assistant.cli.context import console, get_ctx
from job_assistant.llm.base import LLMMessage, LLMRequest
from job_assistant.models.profile import load_profile

PROJECT_ROOT = Path(__file__).resolve().parents[2]
llm_app = typer.Typer(help="LLM provider utilities.", no_args_is_help=True)


def init(
    force_profile: bool = typer.Option(
        False, "--force-profile", help="Overwrite data/profile.json with the example."
    ),
) -> None:
    """Create the data directory, database, profile template and .env."""
    ctx = get_ctx()
    settings = ctx.settings
    _ = ctx.db  # creates tables
    console.print(f"[green]✓[/] Data directory: {settings.data_dir.resolve()}")
    console.print(f"[green]✓[/] Database: {settings.database_url}")

    profile_path = settings.profile_path
    assert profile_path is not None
    example = PROJECT_ROOT / "data" / "profile.example.json"
    if not profile_path.exists() or force_profile:
        if not example.exists():
            console.print(f"[red]Example profile missing at {example}[/]")
            raise typer.Exit(1)
        profile_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(example, profile_path)
        console.print(
            f"[green]✓[/] Created {profile_path} from the example — "
            "[bold]edit it with your real information[/]."
        )
    else:
        console.print(f"[green]✓[/] Profile exists: {profile_path}")

    env_file = PROJECT_ROOT / ".env"
    if not env_file.exists() and (PROJECT_ROOT / ".env.example").exists():
        shutil.copyfile(PROJECT_ROOT / ".env.example", env_file)
        console.print(f"[green]✓[/] Created {env_file} (LLM disabled until you configure it)")

    try:
        missing = load_profile(profile_path).missing_fields()
    except Exception as exc:  # show validation problems but don't fail init
        console.print(f"[yellow]Profile needs fixing:[/] {exc}")
        missing = []
    if missing:
        console.print("[yellow]Profile fields still unknown:[/] " + ", ".join(missing))
    console.print(
        "\nNext: [bold]job-assistant resume import ./resume.pdf[/], then "
        "[bold]job-assistant job add <url>[/]."
    )


@llm_app.command("check")
def llm_check() -> None:
    """Send a tiny test prompt to the configured LLM provider."""
    ctx = get_ctx()
    provider = ctx.llm.provider
    if not provider.available:
        console.print("[yellow]LLM_PROVIDER=none — LLM features are disabled.[/]")
        raise typer.Exit(0)
    response = provider.complete(
        LLMRequest(
            system="You are a connectivity check.",
            messages=[LLMMessage("user", "Reply with the single word OK.")],
            max_tokens=512,
            purpose="llm_check",
        )
    )
    console.print(f"[green]✓[/] {provider.name} / {response.model}: {response.text.strip()[:50]}")
