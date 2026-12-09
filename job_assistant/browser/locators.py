"""Resilient element location: accessible label -> role/name -> id -> name -> tag.

Each strategy must resolve to exactly one element; misses are logged at DEBUG so selector
failures can be diagnosed from ``data/logs/job_assistant.log``.
"""

from __future__ import annotations

import json
from collections.abc import Callable

from playwright.sync_api import Locator

from job_assistant.errors import BrowserError
from job_assistant.models.forms import FieldKind, FormField
from job_assistant.utils.logging import get_logger

log = get_logger(__name__)

_ROLE_FOR_KIND = {
    FieldKind.TEXT: "textbox",
    FieldKind.EMAIL: "textbox",
    FieldKind.TEL: "textbox",
    FieldKind.URL: "textbox",
    FieldKind.TEXTAREA: "textbox",
    FieldKind.COMBOBOX: "combobox",
    FieldKind.SELECT: "combobox",
    FieldKind.CHECKBOX: "checkbox",
}


def _attr(name: str, value: str) -> str:
    return f"[{name}={json.dumps(value)}]"


def locate_field(root: Locator, field: FormField) -> tuple[Locator, str]:
    """Return a locator for a single-element field and the strategy that found it."""
    strategies: list[tuple[str, Callable[[], Locator]]] = []
    if field.label and field.kind != FieldKind.FILE:
        strategies.append(("label", lambda: root.get_by_label(field.label, exact=True)))
        role = _ROLE_FOR_KIND.get(field.kind)
        if role:
            strategies.append(
                (
                    "role",
                    lambda: root.get_by_role(
                        role,
                        name=field.label,  # type: ignore[arg-type]
                        exact=True,
                    ),
                )
            )
    if field.element_id:
        strategies.append(("id", lambda: root.locator(_attr("id", field.element_id or ""))))
    if field.name:
        strategies.append(("name", lambda: root.locator(_attr("name", field.name or ""))))
    strategies.append(("tag", lambda: root.locator(_attr("data-ja-key", field.key))))

    for name, build in strategies:
        try:
            locator = build()
            count = locator.count()
        except Exception as exc:
            log.debug(
                "locator_error",
                key=field.key,
                label=field.label,
                strategy=name,
                error=type(exc).__name__,
            )
            continue
        if count == 1:
            return locator, name
        log.debug("locator_miss", key=field.key, label=field.label, strategy=name, count=count)
    log.warning("locator_failed", key=field.key, label=field.label, kind=field.kind)
    raise BrowserError(f"Could not uniquely locate field '{field.label}'")


def group_options(root: Locator, field: FormField) -> Locator:
    """All radio/checkbox inputs of a group field."""
    return root.locator(_attr("data-ja-key", field.key))
