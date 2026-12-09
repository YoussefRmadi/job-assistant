"""Generic fallback adapter: label-based filling of the largest form on the page.

It never clicks "Apply"/"Next" buttons to reach a form — pass the URL of the form page.
Multi-step wizards are only handled one page at a time.
"""

from __future__ import annotations

from typing import ClassVar
from urllib.parse import urlsplit

from job_assistant.browser.adapters.base import ApplicationAdapter


class GenericAdapter(ApplicationAdapter):
    name = "generic"
    form_selectors: ClassVar[list[str]] = ["form", "[role=form]", "main"]

    @classmethod
    def can_handle(cls, url: str) -> bool:
        return urlsplit(url).scheme in ("http", "https", "file")
