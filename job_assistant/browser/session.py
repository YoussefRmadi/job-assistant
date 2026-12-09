"""Playwright browser lifecycle (optional persistent profile for staying logged in)."""

from __future__ import annotations

from pathlib import Path
from types import TracebackType

from playwright.sync_api import Browser, BrowserContext, Page, Playwright, sync_playwright
from playwright.sync_api import Error as PlaywrightError

from job_assistant.errors import BrowserError
from job_assistant.utils.logging import get_logger

log = get_logger(__name__)


class BrowserSession:
    """Context manager owning Playwright, the browser and one context.

    With ``persistent=True`` the context uses ``profile_dir`` as a real Chromium user-data
    directory, so cookies/logins survive between runs. That directory contains session
    secrets: it lives under ``data/`` which is git-ignored.
    """

    def __init__(
        self,
        *,
        headless: bool = False,
        persistent: bool = False,
        profile_dir: Path | None = None,
        slow_mo_ms: int = 0,
        timeout_ms: int = 15000,
    ) -> None:
        self.headless = headless
        self.persistent = persistent
        self.profile_dir = profile_dir
        self.slow_mo_ms = slow_mo_ms
        self.timeout_ms = timeout_ms
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self.context: BrowserContext | None = None

    def __enter__(self) -> BrowserSession:
        try:
            self._pw = sync_playwright().start()
            chromium = self._pw.chromium
            if self.persistent:
                if self.profile_dir is None:
                    raise BrowserError("Persistent browser requested without a profile dir.")
                self.profile_dir.mkdir(parents=True, exist_ok=True)
                self.context = chromium.launch_persistent_context(
                    str(self.profile_dir),
                    headless=self.headless,
                    slow_mo=self.slow_mo_ms,
                    viewport={"width": 1280, "height": 900},
                )
            else:
                self._browser = chromium.launch(headless=self.headless, slow_mo=self.slow_mo_ms)
                self.context = self._browser.new_context(viewport={"width": 1280, "height": 900})
        except PlaywrightError as exc:
            self.close()
            message = str(exc)
            if "Executable doesn't exist" in message or "playwright install" in message:
                raise BrowserError(
                    "Chromium for Playwright is not installed.",
                    hint="Run `uv run playwright install chromium`.",
                ) from exc
            raise BrowserError(f"Could not start the browser: {message[:300]}") from exc
        self.context.set_default_timeout(self.timeout_ms)
        log.info("browser_started", headless=self.headless, persistent=self.persistent)
        return self

    def new_page(self) -> Page:
        if self.context is None:
            raise BrowserError("Browser session is not started.")
        if self.persistent and self.context.pages:
            return self.context.pages[0]
        return self.context.new_page()

    def close(self) -> None:
        for closer in (
            (lambda: self.context.close()) if self.context else None,
            (lambda: self._browser.close()) if self._browser else None,
            (lambda: self._pw.stop()) if self._pw else None,
        ):
            if closer is None:
                continue
            try:
                closer()
            except Exception as exc:
                log.debug("browser_close_error", error=type(exc).__name__)
        self.context = self._browser = self._pw = None

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()
