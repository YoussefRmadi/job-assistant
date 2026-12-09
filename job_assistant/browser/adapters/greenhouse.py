"""Greenhouse hosted application forms (job-boards.greenhouse.io / boards.greenhouse.io)."""

from __future__ import annotations

import re
from typing import ClassVar
from urllib.parse import urlsplit

from job_assistant.browser.adapters.base import ApplicationAdapter
from job_assistant.ingestion.greenhouse import hosted_application_url, parse_greenhouse_url

_HOST = re.compile(r"(^|\.)greenhouse\.io$", re.IGNORECASE)


class GreenhouseAdapter(ApplicationAdapter):
    name = "greenhouse"
    form_selectors: ClassVar[list[str]] = [
        "form#application-form",
        "form#application_form",
        "#application form",
        "form[action*='applications']",
        "form",
    ]
    field_hints: ClassVar[dict[str, str]] = {
        "first_name": "first_name",
        "last_name": "last_name",
        "preferred_name": "preferred_name",
        "email": "email",
        "phone": "phone",
        "resume": "resume_upload",
        "cover_letter": "cover_letter",
        "candidate-location": "location",
        "job_application_location": "location",
        "school--0": "school",
        "degree--0": "degree",
        "discipline--0": "discipline",
        "gender": "gender",
        "hispanic_ethnicity": "hispanic_latino",
        "race": "race_ethnicity",
        "veteran_status": "veteran_status",
        "disability_status": "disability_status",
    }

    @classmethod
    def can_handle(cls, url: str) -> bool:
        return bool(_HOST.search(urlsplit(url).netloc))

    def application_url(self, url: str) -> str:
        parsed = parse_greenhouse_url(url)
        # Embedded (iframe) forms are opened on the hosted board page instead.
        return hosted_application_url(*parsed) if parsed else url
