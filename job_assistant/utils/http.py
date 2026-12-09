"""Polite HTTP client for fetching public job postings.

We identify ourselves honestly, respect refusals (401/403/429/CAPTCHA pages) and never
attempt to bypass them — the user is pointed at the manual import workflow instead.
"""

from __future__ import annotations

from typing import Any

import httpx

from job_assistant.errors import FetchBlockedError, IngestionError
from job_assistant.utils.logging import get_logger

log = get_logger(__name__)

_BLOCK_MARKERS = (
    "captcha",
    "cf-challenge",
    "are you a robot",
    "access denied",
    "unusual traffic",
    "px-captcha",
)
_MANUAL_HINT = (
    "This site does not allow automated access. Copy the posting text and use "
    "`job-assistant job paste --title ... --company ... --url ...` instead."
)


class HttpClient:
    def __init__(
        self,
        *,
        timeout: float = 20.0,
        user_agent: str = "job-assistant/0.1",
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._client = httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": user_agent, "Accept-Language": "en-US,en;q=0.8"},
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> HttpClient:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _get(self, url: str, **kwargs: Any) -> httpx.Response:
        try:
            response = self._client.get(url, **kwargs)
        except httpx.TimeoutException as exc:
            raise IngestionError(f"Timed out fetching {url}") from exc
        except httpx.HTTPError as exc:
            raise IngestionError(f"Network error fetching {url}: {exc}") from exc
        log.debug("http_get", url=url, status=response.status_code)
        if response.status_code in (401, 403, 429):
            raise FetchBlockedError(
                f"{url} refused automated access (HTTP {response.status_code}).",
                hint=_MANUAL_HINT,
            )
        if response.status_code == 404:
            raise IngestionError(
                f"Not found (HTTP 404): {url}", hint="The posting may have been closed."
            )
        if response.status_code >= 400:
            raise IngestionError(f"HTTP {response.status_code} fetching {url}")
        return response

    def get_json(self, url: str, **kwargs: Any) -> Any:
        response = self._get(url, **kwargs)
        try:
            return response.json()
        except ValueError as exc:
            raise IngestionError(f"Expected JSON from {url}") from exc

    def get_html(self, url: str) -> tuple[str, str]:
        """Return ``(final_url, html)``; raise :class:`FetchBlockedError` on bot walls."""
        response = self._get(url)
        text = response.text
        lowered = text[:20000].lower()
        if any(marker in lowered for marker in _BLOCK_MARKERS) and len(text) < 60000:
            raise FetchBlockedError(f"{url} returned an anti-bot/CAPTCHA page.", hint=_MANUAL_HINT)
        return str(response.url), text
