"""Tailored materials: cover letters (versioned, stored locally, always drafts)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from job_assistant.database.base import Database
from job_assistant.database.repositories import ApplicationRepository
from job_assistant.database.tables import CoverLetterRow
from job_assistant.errors import LLMError
from job_assistant.llm.grounding import Grounding
from job_assistant.llm.service import LLMService


@dataclass(frozen=True)
class CoverLetter:
    id: int
    version: int
    path: Path
    text: str
    warnings: list[str]


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "job"


def generate_cover_letter(
    db: Database, llm: LLMService, grounding: Grounding, out_dir: Path
) -> CoverLetter:
    if grounding.job is None:
        raise LLMError("A job is required to draft a cover letter.")
    draft = llm.draft_cover_letter(grounding)
    if draft.requires_user_input or draft.text is None:
        raise LLMError(
            "The model could not write a grounded cover letter from your profile/resume.",
            hint="Add more detail to your profile or resume, or write the letter yourself.",
        )
    job = grounding.job
    out_dir.mkdir(parents=True, exist_ok=True)
    with db.session() as session:
        repo = ApplicationRepository(session)
        version = repo.next_cover_letter_version(job.id)
        path = out_dir / f"job{job.id}_{_slug(job.company)}_cover_letter_v{version}.txt"
        path.write_text(draft.text + "\n", encoding="utf-8")
        row = repo.add_cover_letter(
            CoverLetterRow(job_id=job.id, version=version, content=draft.text, file_path=str(path))
        )
        return CoverLetter(row.id, version, path, draft.text, draft.warnings)
