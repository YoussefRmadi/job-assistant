"""CLI smoke tests (isolated data dir, no network, no LLM)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from job_assistant.cli import app
from job_assistant.cli.context import reset_ctx

JD = (
    "Requirements:\n- 2+ years of experience with Python\n- SQL and Docker\n"
    "Nice to have:\n- Kubernetes\nFull-time, hybrid in Chicago, IL. $120,000 - $150,000"
)


@pytest.fixture
def runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[CliRunner]:
    monkeypatch.setenv("JOB_ASSISTANT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.setenv("COLUMNS", "200")
    reset_ctx()
    yield CliRunner()
    reset_ctx()


def invoke(runner: CliRunner, *args: str, input: str | None = None) -> str:
    result = runner.invoke(app, list(args), input=input, catch_exceptions=False)
    assert result.exit_code == 0, result.output
    return result.output


def test_first_milestone_flow_without_browser(runner: CliRunner, tmp_path: Path) -> None:
    out = invoke(runner, "init")
    assert "profile.json" in out
    resume = tmp_path / "resume.txt"
    resume.write_text(
        "Alex Example\nalex@example.com\nExperience\nExample Corp — Engineer\n"
        "Skills\nPython, SQL, Kubernetes\n",
        encoding="utf-8",
    )
    out = invoke(runner, "resume", "import", str(resume))
    assert "Imported resume v1" in out

    jd = tmp_path / "jd.txt"
    jd.write_text(JD, encoding="utf-8")
    out = invoke(
        runner,
        "job",
        "paste",
        "--title",
        "Backend Engineer",
        "--company",
        "Acme",
        "--url",
        "https://acme.example/jobs/1",
        "--location",
        "Chicago, IL",
        "-f",
        str(jd),
    )
    assert "Added job 1" in out
    out = invoke(
        runner,
        "job",
        "paste",
        "--title",
        "Backend Engineer",
        "--company",
        "Acme Inc",
        "-f",
        str(jd),
    )
    assert "Already stored as job 1" in out

    out = invoke(runner, "job", "rank")
    assert "Backend Engineer" in out and "Scored 1 job" in out
    out = invoke(runner, "job", "show", "1")
    assert "Fit:" in out and "Strengths:" in out and "Gaps:" in out
    # Kubernetes comes from the resume, so it is not reported as a gap.
    assert "kubernetes preferred" not in out
    out = invoke(runner, "job", "list")
    assert "discovered" in out


def test_status_and_applications(runner: CliRunner, tmp_path: Path) -> None:
    invoke(runner, "init")
    jd = tmp_path / "jd.txt"
    jd.write_text(JD, encoding="utf-8")
    invoke(
        runner, "job", "paste", "--title", "Backend Engineer", "--company", "Acme", "-f", str(jd)
    )
    invoke(runner, "applications", "mark-applied", "1", "--note", "applied on site")
    out = invoke(runner, "applications", "list")
    assert "applied" in out
    out = invoke(runner, "applications", "status", "1", "interviewing")
    assert "applied → interviewing" in out
    result = runner.invoke(app, ["applications", "mark-applied", "1"])
    assert result.exit_code != 0  # duplicate application prevented
    out = invoke(runner, "applications", "show", "1")
    assert "History" in out


def test_answers_commands(runner: CliRunner) -> None:
    invoke(runner, "init")
    out = invoke(
        runner,
        "answers",
        "add",
        "--question",
        "How did you hear about us?",
        "--answer",
        "LinkedIn",
        "--policy",
        "auto_approved",
        "--reuse-for-category",
    )
    assert "referral_source" in out
    out = invoke(runner, "answers", "list")
    assert "LinkedIn" in out
    invoke(runner, "answers", "set-policy", "1", "never_autofill")
    assert "never_autofill" in invoke(runner, "answers", "list")
    assert "sensitive" in invoke(runner, "answers", "classify", "What is your gender?")
    invoke(runner, "answers", "delete", "1")


def test_profile_show_reports_unknowns(runner: CliRunner) -> None:
    invoke(runner, "init")
    out = invoke(runner, "profile", "show")
    assert "Alex Example" in out
    assert "portfolio" not in out.lower() or "unknown" in out.lower()
