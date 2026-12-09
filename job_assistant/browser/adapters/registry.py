"""Pick the application adapter for a URL (site-specific first, generic last)."""

from __future__ import annotations

from job_assistant.browser.adapters.base import ApplicationAdapter
from job_assistant.browser.adapters.generic import GenericAdapter
from job_assistant.browser.adapters.greenhouse import GreenhouseAdapter
from job_assistant.browser.adapters.lever import LeverAdapter
from job_assistant.errors import UnsupportedApplicationError

ADAPTERS: list[type[ApplicationAdapter]] = [GreenhouseAdapter, LeverAdapter, GenericAdapter]


def adapter_for(
    url: str, *, timeout_ms: int = 15000, allow_generic: bool = True
) -> ApplicationAdapter:
    for adapter_cls in ADAPTERS:
        if adapter_cls is GenericAdapter and not allow_generic:
            continue
        if adapter_cls.can_handle(url):
            return adapter_cls(timeout_ms=timeout_ms)
    raise UnsupportedApplicationError(f"No application adapter supports {url}")
