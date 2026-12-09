"""Command-line interface (Typer).

The CLI is split into command-group modules; this package wires them together and turns
expected errors (:class:`JobAssistantError`) into clean messages instead of tracebacks.
"""

from __future__ import annotations

import sys

import typer

from job_assistant.cli.apply_cmds import apply
from job_assistant.cli.context import err_console
from job_assistant.cli.job_cmds import job_app
from job_assistant.cli.profile_cmds import profile_app, resume_app
from job_assistant.cli.setup_cmds import init, llm_app
from job_assistant.cli.tracking_cmds import answers_app, applications_app
from job_assistant.errors import JobAssistantError

app = typer.Typer(
    name="job-assistant",
    help="Personal job application assistant. Autofills applications and ALWAYS stops before "
    "submit.",
    no_args_is_help=True,
    pretty_exceptions_enable=False,
)
app.command("init")(init)
app.command("apply")(apply)
app.add_typer(profile_app, name="profile")
app.add_typer(resume_app, name="resume")
app.add_typer(job_app, name="job")
app.add_typer(applications_app, name="applications")
app.add_typer(answers_app, name="answers")
app.add_typer(llm_app, name="llm")


def main() -> None:
    try:
        app()
    except JobAssistantError as exc:
        err_console.print(f"[bold red]Error:[/] {exc}")
        if exc.hint:
            err_console.print(f"[yellow]Hint:[/] {exc.hint}")
        sys.exit(1)
    except KeyboardInterrupt:
        err_console.print("\nInterrupted — nothing was submitted.")
        sys.exit(130)
