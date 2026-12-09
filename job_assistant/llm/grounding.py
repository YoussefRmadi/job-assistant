"""Build the grounding context (profile + resume + posting) for writing prompts,
and verify generated text against it."""

from __future__ import annotations

import json
from dataclasses import dataclass

from job_assistant.matching.skills import detect_skills, skill_in_text
from job_assistant.models.job import JobRecord
from job_assistant.models.profile import Profile

MAX_RESUME_CHARS = 20000
MAX_POSTING_CHARS = 20000


@dataclass(frozen=True)
class Grounding:
    profile: Profile
    resume_text: str | None
    job: JobRecord | None

    def candidate_text(self) -> str:
        """All text describing the candidate (used for grounding checks)."""
        return "\n".join([self.profile.model_dump_json(), self.resume_text or ""])

    def render(self) -> str:
        profile_json = json.dumps(
            self.profile.model_dump(mode="json", exclude={"preferences"}), indent=1
        )
        blocks = [f"<profile>\n{profile_json}\n</profile>"]
        resume = (self.resume_text or "(no resume imported)")[:MAX_RESUME_CHARS]
        blocks.append(f"<resume>\n{resume}\n</resume>")
        if self.job is not None:
            posting = (
                f"Title: {self.job.title}\nCompany: {self.job.company}\n"
                f"Location: {self.job.location or 'not stated'}\n\n"
                f"{self.job.description[:MAX_POSTING_CHARS]}"
            )
            blocks.append(f"<job_posting>\n{posting}\n</job_posting>")
        return "\n\n".join(blocks)


def ungrounded_skills(generated: str, grounding: Grounding) -> list[str]:
    """Skills mentioned in generated text that the candidate never listed.

    Skills that are only mentioned because the *job* asks for them are still flagged:
    the generated text must not imply the candidate has them.
    """
    candidate = grounding.candidate_text()
    return [s for s in detect_skills(generated) if not skill_in_text(s, candidate)]
