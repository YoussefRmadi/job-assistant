"""Lever hosted application forms (jobs.lever.co/<company>/<id>/apply)."""

from __future__ import annotations

import re
from typing import ClassVar

from playwright.sync_api import Page

from job_assistant.browser.adapters.base import ApplicationAdapter
from job_assistant.utils.logging import get_logger

log = get_logger(__name__)

_LEVER = re.compile(r"^https?://jobs\.(eu\.)?lever\.co/", re.IGNORECASE)


class LeverAdapter(ApplicationAdapter):
    name = "lever"
    form_selectors: ClassVar[list[str]] = [
        "form#application-form",
        "form.application-form",
        "form[action*='apply']",
        "form",
    ]
    field_hints: ClassVar[dict[str, str]] = {
        "name": "full_name",
        "email": "email",
        "phone": "phone",
        "location": "location",
        "org": "current_company",
        "urls[LinkedIn]": "linkedin",
        "urls[GitHub]": "github",
        "urls[Portfolio]": "portfolio",
        "urls[Other]": "website",
        "resume": "resume_upload",
        "comments": "additional_info",
        "eeo[gender]": "gender",
        "eeo[race]": "race_ethnicity",
        "eeo[veteran]": "veteran_status",
        "eeo[disability]": "disability_status",
        "eeo[disabilitySignature]": "disability_status",
        "eeo[disabilitySignatureDate]": "disability_status",
    }

    @classmethod
    def can_handle(cls, url: str) -> bool:
        return bool(_LEVER.match(url))

    def application_url(self, url: str) -> str:
        base = url.split("?")[0].rstrip("/")
        return base if base.endswith("/apply") else f"{base}/apply"

    def after_upload(self, page: Page) -> None:
        # Lever parses the uploaded resume and may prefill fields; let it finish so our
        # profile values are written afterwards.
        try:
            page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            log.debug("lever_resume_parse_wait_timeout")
