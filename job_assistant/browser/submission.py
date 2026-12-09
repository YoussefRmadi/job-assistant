"""Submission safety.

This module is the ONLY place that knows what a submit control looks like, and it
contains no code that clicks one. Its jobs are:

* :class:`SubmissionLock` — while autofill runs, block every form ``submit`` event and
  every click on a submit-like control (defence against Enter-key implicit submission or
  a mis-targeted click). The lock is released before the page is handed to you.
* :func:`assert_not_submit_control` — called by every control helper before it clicks.
* :func:`mark_submit_controls` — outline the submit button so you know what *you* click.
* :func:`looks_submitted` — heuristically detect that you submitted, to suggest the status.

There is deliberately no auto-submit function. Submitting is always a human action.
"""

from __future__ import annotations

import re
from types import TracebackType

from playwright.sync_api import Locator, Page

from job_assistant.errors import SubmissionBlockedError
from job_assistant.utils.logging import get_logger

log = get_logger(__name__)

SUBMIT_TEXT = re.compile(
    r"\b(submit|apply|send application|send|finish|complete application)\b", re.IGNORECASE
)

_SUBMIT_PREDICATE_JS = r"""
(el) => {
  const tag = el.tagName;
  const type = (el.getAttribute('type') || '').toLowerCase();
  if (tag === 'INPUT' && (type === 'submit' || type === 'image')) return true;
  if (tag === 'BUTTON' && (type === '' || type === 'submit')) {
    return !!el.closest('form') || /submit|apply|send/i.test(el.textContent || '');
  }
  if (el.getAttribute('role') === 'button' || tag === 'A' || tag === 'BUTTON') {
    return /\b(submit|send application|apply now|submit application)\b/i.test(el.textContent || '');
  }
  return false;
}
"""

_LOCK_JS = r"""
() => {
  if (window.__jaLockInstalled) { window.__jaLock = true; return; }
  window.__jaLockInstalled = true;
  window.__jaLock = true;
  window.__jaBlocked = 0;
  const isSubmit = __IS_SUBMIT__;
  document.addEventListener('submit', e => {
    if (window.__jaLock) { e.preventDefault(); e.stopImmediatePropagation(); window.__jaBlocked++; }
  }, true);
  document.addEventListener('click', e => {
    if (!window.__jaLock) return;
    const t = e.target && e.target.closest && e.target.closest('button, input, a, [role=button]');
    if (t && isSubmit(t)) { e.preventDefault(); e.stopImmediatePropagation(); window.__jaBlocked++; }
  }, true);
  const origSubmit = HTMLFormElement.prototype.submit;
  const origRequest = HTMLFormElement.prototype.requestSubmit;
  HTMLFormElement.prototype.submit = function () {
    if (window.__jaLock) { window.__jaBlocked++; return; } return origSubmit.call(this);
  };
  if (origRequest) HTMLFormElement.prototype.requestSubmit = function (...a) {
    if (window.__jaLock) { window.__jaBlocked++; return; } return origRequest.apply(this, a);
  };
}
""".replace("__IS_SUBMIT__", _SUBMIT_PREDICATE_JS.strip())


class SubmissionLock:
    """Context manager that blocks form submission while the assistant is filling."""

    def __init__(self, page: Page) -> None:
        self.page = page
        self.blocked_attempts = 0

    def __enter__(self) -> SubmissionLock:
        self.page.evaluate(_LOCK_JS)
        log.debug("submission_lock_engaged")
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        try:
            self.blocked_attempts = int(self.page.evaluate("() => window.__jaBlocked || 0"))
            self.page.evaluate("() => { window.__jaLock = false; }")
        except Exception as err:  # page may have navigated; never mask the original error
            log.warning("submission_lock_release_failed", error=type(err).__name__)
        if self.blocked_attempts:
            log.warning("submission_attempts_blocked", count=self.blocked_attempts)


def is_submit_control(locator: Locator) -> bool:
    try:
        return bool(locator.evaluate(_SUBMIT_PREDICATE_JS))
    except Exception:
        return False


def assert_not_submit_control(locator: Locator) -> None:
    if is_submit_control(locator):
        raise SubmissionBlockedError("Refusing to interact with a submit control.")


def find_submit_controls(root: Locator) -> Locator:
    return (
        root.locator("button, input[type=submit], [role=button]")
        .filter(has_text=SUBMIT_TEXT)
        .or_(root.locator("input[type=submit]"))
    )


def mark_submit_controls(page: Page, root: Locator) -> int:
    """Outline submit controls (without touching them) so the user can find them."""
    count = 0
    for candidate in find_submit_controls(root).all():
        if not is_submit_control(candidate):
            continue
        try:
            candidate.evaluate(
                "el => { el.style.outline = '3px dashed #7c3aed'; el.style.outlineOffset = '3px';"
                " el.title = 'Job Assistant will NOT click this. Review, then submit yourself.'; }"
            )
            count += 1
        except Exception:
            continue
    return count


_CONFIRMATION = re.compile(
    r"thank you for (applying|your application|your interest)|application (has been )?"
    r"(submitted|received)|we('ve| have) received your application",
    re.IGNORECASE,
)


def looks_submitted(page: Page, original_url: str) -> bool:
    """Best-effort check whether the user has submitted (page closed -> unknown/False)."""
    try:
        if page.is_closed():
            return False
        body = page.locator("body").inner_text(timeout=2000)[:5000]
    except Exception:
        return False
    return bool(_CONFIRMATION.search(body)) or (
        "confirmation" in page.url and page.url != original_url
    )
