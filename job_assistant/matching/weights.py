"""Configurable scoring weights.

Override by creating ``data/scoring_weights.json`` (see ``data/scoring_weights.example.json``).
Weights are relative — they do not need to sum to 100.
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from job_assistant.errors import ConfigError


class ComponentWeights(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: float = Field(default=20, ge=0)
    required_skills: float = Field(default=25, ge=0)
    preferred_skills: float = Field(default=8, ge=0)
    experience: float = Field(default=12, ge=0)
    education: float = Field(default=5, ge=0)
    location: float = Field(default=8, ge=0)
    remote: float = Field(default=8, ge=0)
    employment_type: float = Field(default=4, ge=0)
    salary: float = Field(default=6, ge=0)
    industry: float = Field(default=4, ge=0)


class ScoringWeights(BaseModel):
    model_config = ConfigDict(extra="forbid")

    components: ComponentWeights = Field(default_factory=ComponentWeights)
    # Score used for a component when the *job* doesn't state the information
    # (e.g. salary not listed). Components the *user* has no preference for are excluded.
    unknown_component_score: float = Field(default=0.6, ge=0, le=1)
    excluded_title_cap: int = Field(default=15, ge=0, le=100)
    avoided_industry_cap: int = Field(default=25, ge=0, le=100)
    # Fraction of the experience score lost per missing year, relative to the requirement.
    experience_shortfall_floor: float = Field(default=0.2, ge=0, le=1)

    @model_validator(mode="after")
    def _non_zero(self) -> ScoringWeights:
        if sum(self.components.model_dump().values()) <= 0:
            raise ValueError("at least one component weight must be positive")
        return self


def load_weights(path: Path | None) -> ScoringWeights:
    if path is None or not path.exists():
        return ScoringWeights()
    try:
        return ScoringWeights.model_validate(json.loads(path.read_text(encoding="utf-8")))
    except (json.JSONDecodeError, ValidationError) as exc:
        raise ConfigError(f"Invalid scoring weights file {path}: {exc}") from exc
