"""Typed fill operations for each kind of form control.

Every helper verifies it is not touching a submit control and never presses Enter.
"""

from __future__ import annotations

from pathlib import Path

from playwright.sync_api import Locator, Page

from job_assistant.application.field_mapping import match_option
from job_assistant.browser.locators import group_options, locate_field
from job_assistant.browser.submission import assert_not_submit_control
from job_assistant.errors import BrowserError
from job_assistant.models.forms import FieldDecision, FieldKind, FormField
from job_assistant.utils.text import normalize_text

_AFFIRMATIVE = {"yes", "true", "checked", "on", "1", "i agree"}


def fill_decision(
    page: Page, root: Locator, decision: FieldDecision, timeout_ms: int = 5000
) -> str:
    """Apply one decision to the page. Returns the locator strategy used."""
    field = decision.field
    value = decision.value
    if field.kind in (FieldKind.RADIO, FieldKind.CHECKBOX_GROUP):
        _choose_in_group(root, decision)
        return "group"
    locator, strategy = locate_field(root, field)
    assert_not_submit_control(locator)
    if value is None:
        raise BrowserError(f"No value to fill for '{field.label}'")
    if field.kind == FieldKind.FILE:
        path = Path(value)
        if not path.exists():
            raise BrowserError(f"File to upload does not exist: {path.name}")
        locator.set_input_files(str(path), timeout=timeout_ms)
    elif field.kind == FieldKind.SELECT:
        locator.select_option(label=value, timeout=timeout_ms)
    elif field.kind == FieldKind.CHECKBOX:
        if normalize_text(value) in _AFFIRMATIVE:
            locator.check(timeout=timeout_ms)
        else:
            locator.uncheck(timeout=timeout_ms)
    elif field.kind == FieldKind.COMBOBOX:
        _fill_combobox(page, locator, value, timeout_ms)
    else:
        locator.fill(value, timeout=timeout_ms)
    return strategy


def _choose_in_group(root: Locator, decision: FieldDecision) -> None:
    wanted = decision.values or ([decision.value] if decision.value else [])
    if not wanted:
        raise BrowserError(f"No option chosen for '{decision.field.label}'")
    inputs = group_options(root, decision.field)
    for want in wanted:
        clicked = False
        for idx in range(inputs.count()):
            option = inputs.nth(idx)
            if option.get_attribute("data-ja-option") == want:
                assert_not_submit_control(option)
                option.check()
                clicked = True
                break
        if not clicked:
            raise BrowserError(f"Option '{want}' not found for '{decision.field.label}'")


def _dropdown_options(page: Page, combobox: Locator) -> Locator:
    """Options of the listbox this combobox opened (never native <select> options)."""
    for attr in ("aria-controls", "aria-owns"):
        listbox_id = combobox.get_attribute(attr)
        if listbox_id:
            scoped = page.locator(f'[id="{listbox_id}"] [role="option"]')
            if scoped.count():
                return scoped
    return page.locator('[role="option"]')


def read_combobox_options(
    page: Page, root: Locator, field: FormField, timeout_ms: int = 1500, limit: int = 400
) -> list[str]:
    """Open a custom dropdown, read its options, and close it again without choosing."""
    locator, _ = locate_field(root, field)
    assert_not_submit_control(locator)
    locator.click(timeout=timeout_ms)
    options = page.locator('[role="option"]')
    try:
        options.first.wait_for(state="visible", timeout=timeout_ms)
        options = _dropdown_options(page, locator)
        texts = [t.strip() for t in options.all_inner_texts()][:limit]
    except Exception:
        texts = []  # async/search-as-you-type dropdowns show nothing until typed into
    page.keyboard.press("Escape")
    return [t for t in texts if t]


def _fill_combobox(page: Page, locator: Locator, value: str, timeout_ms: int) -> None:
    """Type into a custom dropdown and click the matching option (no Enter key)."""
    locator.click(timeout=timeout_ms)
    locator.fill(value, timeout=timeout_ms)
    options = page.locator('[role="option"]')
    try:
        options.first.wait_for(state="visible", timeout=timeout_ms)
    except Exception as exc:
        page.keyboard.press("Escape")
        raise BrowserError(f"No dropdown options appeared for '{value}'") from exc
    options = _dropdown_options(page, locator)
    texts = [t.strip() for t in options.all_inner_texts()]
    chosen = match_option(value, texts)
    if chosen is None:
        page.keyboard.press("Escape")
        raise BrowserError(
            f"No unambiguous dropdown option for '{value}' ({len(texts)} options shown)"
        )
    target = options.nth(texts.index(chosen))
    assert_not_submit_control(target)
    target.click(timeout=timeout_ms)
