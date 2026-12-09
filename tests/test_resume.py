from __future__ import annotations

from pathlib import Path

import pytest

from job_assistant.database.base import Database
from job_assistant.errors import ResumeError
from job_assistant.resume.importer import extract_text, import_resume
from job_assistant.resume.parser import parse_resume_text

RESUME = """Test Person
test.person@example.com | (555) 010-0000 | linkedin.com/in/test-person
SUMMARY
Backend engineer.
Experience
Acme Corp - Software Engineer, 2022-Present
- Built REST APIs with Python and FastAPI
Education
Test University, B.S. Computer Science
Skills
Python, SQL, Docker, Kubernetes
"""


def make_pdf(path: Path, lines: list[str]) -> None:
    """Write a minimal but valid single-page PDF with real (extractable) text."""
    content = (
        "BT /F1 11 Tf 50 750 Td 14 TL "
        + " ".join(
            "(" + line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ") '"
            for line in lines
        )
        + " ET"
    )
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        "/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(content)} >>\nstream\n{content}\nendstream",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{obj}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    ).encode()
    path.write_bytes(out)


def test_parse_sections_and_skills() -> None:
    data = parse_resume_text(RESUME)
    headings = [s.heading for s in data.sections]
    assert headings == ["header", "summary", "experience", "education", "skills"]
    assert data.contact_email == "test.person@example.com"
    assert {"python", "fastapi", "sql", "docker", "kubernetes", "rest apis"} <= set(data.skills)
    assert data.unknown == []


def test_missing_sections_are_reported_unknown() -> None:
    data = parse_resume_text("Just a name\nand some words about me that go on for a while.")
    assert any("experience" in u for u in data.unknown)
    assert any("email" in u for u in data.unknown)


def test_import_text_preserves_original_and_versions(tmp_path: Path, db: Database) -> None:
    src = tmp_path / "resume.txt"
    src.write_text(RESUME, encoding="utf-8")
    store = tmp_path / "store"
    first = import_resume(src, db=db, resumes_dir=store)
    assert first.version == 1 and not first.already_imported
    assert first.stored_path.read_bytes() == src.read_bytes()
    again = import_resume(src, db=db, resumes_dir=store)
    assert again.already_imported and again.version == 1
    src.write_text(RESUME + "\nCertifications\nNone yet\n", encoding="utf-8")
    second = import_resume(src, db=db, resumes_dir=store)
    assert second.version == 2


def test_import_pdf(tmp_path: Path, db: Database) -> None:
    pdf = tmp_path / "resume.pdf"
    make_pdf(pdf, RESUME.splitlines())
    text = extract_text(pdf)
    assert "Acme Corp" in text
    result = import_resume(pdf, db=db, resumes_dir=tmp_path / "store")
    assert "python" in result.data.skills
    assert result.stored_path.suffix == ".pdf"


def test_rejects_unsupported_and_empty(tmp_path: Path) -> None:
    docx = tmp_path / "resume.docx"
    docx.write_bytes(b"PK")
    with pytest.raises(ResumeError):
        extract_text(docx)
    empty = tmp_path / "empty.txt"
    empty.write_text("hi", encoding="utf-8")
    with pytest.raises(ResumeError):
        extract_text(empty)
