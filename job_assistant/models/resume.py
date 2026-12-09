"""Structured resume data extracted from an original document.

Only content that literally appears in the source document is kept. ``unknown`` lists
facts we could not extract, so they can be asked for instead of guessed.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class ResumeSection(BaseModel):
    heading: str
    lines: list[str] = Field(default_factory=list)


class ResumeData(BaseModel):
    """Heuristically (and optionally LLM-) structured resume content."""

    contact_email: str | None = None
    contact_phone: str | None = None
    links: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    sections: list[ResumeSection] = Field(default_factory=list)
    unknown: list[str] = Field(default_factory=list)

    def section(self, name: str) -> ResumeSection | None:
        name = name.lower()
        for section in self.sections:
            if section.heading.lower() == name:
                return section
        return None
