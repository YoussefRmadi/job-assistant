"""Import a resume (PDF / TXT / MD): preserve the original, extract text, structure it."""

from __future__ import annotations

import hashlib
import shutil
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from job_assistant.database.base import Database
from job_assistant.database.repositories import ResumeRepository
from job_assistant.database.tables import ResumeRow
from job_assistant.errors import ResumeError
from job_assistant.models.resume import ResumeData
from job_assistant.resume.parser import parse_resume_text
from job_assistant.utils.logging import get_logger

log = get_logger(__name__)

SUPPORTED_SUFFIXES = {".pdf", ".txt", ".md"}


def extract_text(path: Path) -> str:
    """Extract plain text from a PDF or text resume."""
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise ResumeError(
            f"Unsupported resume format '{suffix}'.",
            hint="Provide a .pdf, .txt or .md file (export .docx to PDF first).",
        )
    if suffix == ".pdf":
        try:
            reader = PdfReader(str(path))
            if reader.is_encrypted:
                raise ResumeError("The PDF is encrypted; export an unlocked copy.")
            text = "\n".join((page.extract_text() or "") for page in reader.pages)
        except PdfReadError as exc:
            raise ResumeError(f"Could not read PDF {path.name}: {exc}") from exc
    else:
        text = path.read_text(encoding="utf-8", errors="replace")
    text = text.replace("\x00", "").strip()
    if len(text) < 50:
        raise ResumeError(
            f"Extracted only {len(text)} characters from {path.name}.",
            hint="The PDF may be a scanned image. Provide a text-based PDF or a .txt copy.",
        )
    return text


@dataclass
class ImportResult:
    resume_id: int
    version: int
    stored_path: Path
    data: ResumeData
    already_imported: bool


def import_resume(
    path: Path, *, db: Database, resumes_dir: Path, label: str | None = None
) -> ImportResult:
    """Copy the original into ``resumes_dir``, parse it and store a new active version.

    Re-importing an identical file reactivates the existing version instead of duplicating.
    """
    path = path.expanduser().resolve()
    if not path.is_file():
        raise ResumeError(f"Resume file not found: {path}")
    raw = path.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()

    with db.session() as session:
        repo = ResumeRepository(session)
        existing = repo.by_sha(sha)
        if existing is not None:
            repo.activate(existing.id)
            return ImportResult(
                existing.id,
                existing.version,
                Path(existing.stored_path),
                ResumeData.model_validate(existing.structured),
                True,
            )

        text = extract_text(path)
        data = parse_resume_text(text)
        version = repo.next_version()
        resumes_dir.mkdir(parents=True, exist_ok=True)
        stored = resumes_dir / f"v{version:03d}_{sha[:8]}{path.suffix.lower()}"
        shutil.copy2(path, stored)  # the original is preserved byte-for-byte
        row = repo.add(
            ResumeRow(
                version=version,
                label=label,
                original_filename=path.name,
                stored_path=str(stored),
                sha256=sha,
                text=text,
                structured=data.model_dump(),
            )
        )
        log.info(
            "resume_imported", version=version, sections=len(data.sections), skills=len(data.skills)
        )
        return ImportResult(row.id, version, stored, data, False)
