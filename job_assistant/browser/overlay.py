"""Visual review aids injected into the page (outlines, tooltips, banner).

Purely cosmetic: nothing here changes field values or submits anything.
"""

from __future__ import annotations

from playwright.sync_api import Locator, Page

from job_assistant.models.forms import DecisionStatus, FieldDecision, FillOutcome

COLORS = {
    "filled": "#16a34a",  # green
    "draft": "#ea580c",  # orange — check the wording
    "review": "#dc2626",  # red — you must answer
    "failed": "#dc2626",
}

_MARK_JS = r"""
(root, marks) => {
  for (const m of marks) {
    const els = root.querySelectorAll('[data-ja-key="' + CSS.escape(m.key) + '"]');
    if (!els.length) continue;
    let target = els[0];
    if (els.length > 1 || target.type === 'radio' || target.type === 'file' ||
        target.getAttribute('role') === 'combobox') {
      target = target.closest('fieldset, [role=radiogroup], .application-question, .field, ' +
                              '.form-field, li, div') || target;
    }
    target.style.outline = '3px solid ' + m.color;
    target.style.outlineOffset = '2px';
    target.title = 'Job Assistant: ' + m.note;
  }
}
"""

_BANNER_JS = r"""
(text) => {
  let b = document.getElementById('job-assistant-banner');
  if (!b) {
    b = document.createElement('div');
    b.id = 'job-assistant-banner';
    b.setAttribute('role', 'status');
    b.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:2147483647;' +
      'background:#1e293b;color:#fff;font:14px/1.4 system-ui,sans-serif;padding:10px 16px;' +
      'box-shadow:0 2px 6px rgba(0,0,0,.3);';
    const close = document.createElement('button');
    close.type = 'button';
    close.textContent = 'Hide';
    close.style.cssText = 'float:right;margin-left:12px;';
    close.onclick = () => b.remove();
    b.appendChild(close);
    b.appendChild(document.createElement('span'));
    document.body.appendChild(b);
  }
  b.querySelector('span').textContent = text;
}
"""


def _color_for(decision: FieldDecision, failed: bool) -> str | None:
    if failed:
        return COLORS["failed"]
    if decision.status == DecisionStatus.FILLED:
        return COLORS["filled"]
    if decision.status == DecisionStatus.DRAFT:
        return COLORS["draft"]
    if decision.status in (DecisionStatus.NEEDS_REVIEW, DecisionStatus.SENSITIVE):
        return COLORS["review"]
    return None


def highlight_fields(
    root: Locator, decisions: list[FieldDecision], outcomes: list[FillOutcome]
) -> None:
    failed = {o.key for o in outcomes if not o.success}
    marks = []
    for d in decisions:
        color = _color_for(d, d.field.key in failed)
        if color:
            note = "fill failed" if d.field.key in failed else f"{d.status.value}: {d.reason}"
            marks.append({"key": d.field.key, "color": color, "note": note})
    root.evaluate(_MARK_JS, marks)


def show_banner(page: Page, needs_attention: int) -> None:
    text = (
        f"Job Assistant: NOTHING HAS BEEN SUBMITTED. {needs_attention} field(s) need your "
        "attention (red = answer it, orange = check the draft, green = filled from your "
        "profile). Review everything, then click Submit yourself."
    )
    page.evaluate(_BANNER_JS, text)
