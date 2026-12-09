"""Match scoring results."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ComponentScore(BaseModel):
    name: str
    weight: float
    score: float | None = Field(default=None, ge=0, le=1)  # None = not applicable/unknown
    strengths: list[str] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    unknowns: list[str] = Field(default_factory=list)

    @property
    def applicable(self) -> bool:
        return self.score is not None


class MatchResult(BaseModel):
    score: int = Field(ge=0, le=100)
    components: list[ComponentScore]
    strengths: list[str] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    unknowns: list[str] = Field(default_factory=list)
    caps: list[str] = Field(default_factory=list)  # hard caps applied (e.g. excluded title)
    narrative: str | None = None  # optional LLM-written summary

    def format_text(self) -> str:
        lines = [f"Fit: {self.score}/100", ""]
        if self.caps:
            lines += ["Warnings:", *[f"  * {c}" for c in self.caps], ""]
        lines += ["Strengths:", *([f"  * {s}" for s in self.strengths] or ["  (none)"]), ""]
        lines += ["Gaps:", *([f"  * {g}" for g in self.gaps] or ["  (none)"])]
        if self.unknowns:
            lines += ["", "Needs your input:", *[f"  * {u}" for u in self.unknowns]]
        if self.narrative:
            lines += ["", "Summary:", f"  {self.narrative}"]
        return "\n".join(lines)
