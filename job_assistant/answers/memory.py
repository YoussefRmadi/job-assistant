"""Answer memory lookup: find a previously approved answer for a question."""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher

from job_assistant.answers.classifier import CATEGORY_REUSABLE, QuestionCategory
from job_assistant.database.repositories import AnswerRepository
from job_assistant.models.enums import AnswerPolicy
from job_assistant.utils.text import normalize_text

FUZZY_THRESHOLD = 0.88


@dataclass(frozen=True)
class RememberedAnswer:
    id: int
    question: str
    answer: str
    policy: AnswerPolicy
    match: str  # "exact" | "similar" | "category"


class AnswerMemory:
    def __init__(self, repo: AnswerRepository) -> None:
        self.repo = repo
        self._rows = list(repo.list())

    def lookup(self, question: str, category: QuestionCategory) -> RememberedAnswer | None:
        normalized = normalize_text(question)
        for row in self._rows:
            if row.normalized_question == normalized:
                return RememberedAnswer(row.id, row.question, row.answer, row.policy, "exact")
        best: tuple[float, int] | None = None
        for idx, row in enumerate(self._rows):
            if row.category != category.value:
                continue
            ratio = SequenceMatcher(None, row.normalized_question, normalized).ratio()
            if ratio >= FUZZY_THRESHOLD and (best is None or ratio > best[0]):
                best = (ratio, idx)
        if best is not None:
            row = self._rows[best[1]]
            return RememberedAnswer(row.id, row.question, row.answer, row.policy, "similar")
        if category in CATEGORY_REUSABLE:
            for row in self._rows:
                if row.category == category.value and row.reuse_for_category:
                    return RememberedAnswer(
                        row.id, row.question, row.answer, row.policy, "category"
                    )
        return None
