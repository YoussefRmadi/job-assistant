"""Discover the fields of an application form from the live DOM.

Labels are resolved the way assistive technology resolves them (``<label for>``, wrapping
labels, ``aria-labelledby``, ``aria-label``, fieldset legends), falling back to nearby
question text. Each discovered element is tagged with ``data-ja-key`` purely as a
last-resort locator; primary locators are label/role/id based (see ``locators.py``).
"""

from __future__ import annotations

from typing import Any

from playwright.sync_api import Locator

from job_assistant.errors import FormInspectionError
from job_assistant.models.forms import FieldKind, FormField
from job_assistant.utils.logging import get_logger

log = get_logger(__name__)

_INSPECT_JS = r"""
(root) => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  // Required markers: "*" (most ATSs) and "✱" (Lever).
  const stripReq = s => clean(s).replace(/\s*[*✱]+\s*$/, '').replace(/\(required\)/ig, '').trim();
  const isVisible = el => {
    if (el.type === 'file') return true;
    const st = getComputedStyle(el);
    if (st.display === 'none' || st.visibility === 'hidden') return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const textOf = el => {
    if (!el) return '';
    const c = el.cloneNode(true);
    c.querySelectorAll('input,select,textarea,script,style,button,[aria-hidden="true"]')
      .forEach(n => n.remove());
    return clean(c.textContent);
  };
  const byIds = ids => ids.split(/\s+/).map(id => document.getElementById(id))
      .filter(Boolean).map(textOf).join(' ');
  const ownLabel = el => {
    if (el.labels && el.labels.length) {
      const t = Array.from(el.labels).map(textOf).filter(Boolean).join(' ');
      if (t) return t;
    }
    const lb = el.getAttribute('aria-labelledby');
    if (lb) { const t = byIds(lb); if (t) return t; }
    if (el.getAttribute('aria-label')) return clean(el.getAttribute('aria-label'));
    return '';
  };
  const groupLabel = el => {
    const fs = el.closest('fieldset');
    if (fs) { const lg = fs.querySelector('legend'); if (lg && textOf(lg)) return textOf(lg); }
    const grp = el.closest('[role="radiogroup"],[role="group"]');
    if (grp) {
      const lb = grp.getAttribute('aria-labelledby');
      if (lb && byIds(lb)) return byIds(lb);
      if (grp.getAttribute('aria-label')) return clean(grp.getAttribute('aria-label'));
    }
    let node = el.parentElement;
    for (let i = 0; i < 6 && node && node !== root.parentElement; i++, node = node.parentElement) {
      const cands = node.querySelectorAll(':scope > label, :scope > legend, :scope > p, ' +
        ':scope > h3, :scope > h4, :scope > .application-label, :scope > [class*="label"], ' +
        ':scope > [class*="question"], :scope > [class*="title"]');
      for (const cand of cands) {
        if (cand.contains(el)) continue;
        if (cand.querySelector('input[type=radio],input[type=checkbox]')) continue;
        const t = textOf(cand);
        if (t) return t;
      }
    }
    return '';
  };
  const isRequired = (el, label) => el.required || el.getAttribute('aria-required') === 'true'
      || /[*✱]\s*$/.test(clean(label)) || /\(required\)/i.test(label);

  const fields = [];
  const groups = new Map();
  const seenKeys = new Set();
  let n = 0;
  for (const el of root.querySelectorAll('input, select, textarea')) {
    const type = (el.getAttribute('type') || el.tagName).toLowerCase();
    if (['hidden', 'submit', 'button', 'reset', 'image'].includes(type)) continue;
    if (el.disabled || !isVisible(el)) continue;
    // Skip helper inputs custom widgets render for native validation (e.g. react-select's
    // hidden "required" input): not focusable and hidden from assistive technology.
    if (el.getAttribute('aria-hidden') === 'true' || (el.tabIndex === -1 && !el.id && !el.name
        && el.getAttribute('role') !== 'combobox')) continue;
    const sameNameBoxes = type === 'checkbox' && el.name
      ? root.querySelectorAll('input[type=checkbox][name="' + CSS.escape(el.name) + '"]').length : 0;
    if (type === 'radio' || sameNameBoxes > 1) {
      const gname = el.name || ('ja-group-' + (n++));
      let g = groups.get(gname);
      if (!g) {
        const raw = groupLabel(el) || gname;
        g = {key: gname, label: stripReq(raw), raw, kind: type === 'radio' ? 'radio' : 'checkbox_group',
             required: false, options: [], element_id: null, name: el.name || null,
             placeholder: null, current_value: null};
        groups.set(gname, g); fields.push(g);
      }
      const opt = ownLabel(el) || clean(el.value);
      g.options.push(opt);
      g.required = g.required || isRequired(el, g.raw);
      if (el.checked) g.current_value = opt;
      el.setAttribute('data-ja-key', gname);
      el.setAttribute('data-ja-option', opt);
      continue;
    }
    let key = el.id || el.name || ('ja-' + (n++));
    if (seenKeys.has(key)) key = key + '-' + (n++);
    seenKeys.add(key);
    let kind;
    const role = el.getAttribute('role');
    if (el.tagName === 'SELECT') kind = 'select';
    else if (el.tagName === 'TEXTAREA') kind = 'textarea';
    else if (role === 'combobox') kind = 'combobox';
    else if (type === 'checkbox') kind = 'checkbox';
    else if (['text', 'email', 'tel', 'url', 'number', 'date', 'file'].includes(type)) kind = type;
    else kind = 'text';
    const raw = ownLabel(el) || groupLabel(el) || el.getAttribute('placeholder') || el.name || '';
    let options = [];
    if (kind === 'select') {
      options = Array.from(el.options).filter(o => o.value !== '' && !o.disabled)
        .map(o => clean(o.text));
    }
    let current = null;
    if (kind === 'checkbox') current = el.checked ? 'checked' : null;
    else if (kind === 'select') current = el.selectedIndex > 0 || (el.value && el.value !== '')
      ? clean(el.options[el.selectedIndex]?.text) : null;
    else if (kind === 'file') current = el.files && el.files.length ? el.files[0].name : null;
    else current = el.value || null;
    el.setAttribute('data-ja-key', key);
    fields.push({key, label: stripReq(raw), kind, required: isRequired(el, raw), options,
                 element_id: el.id || null, name: el.name || null,
                 placeholder: el.getAttribute('placeholder'), current_value: current});
  }
  return fields;
}
"""

_READ_JS = r"""
(root) => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const out = {};
  for (const el of root.querySelectorAll('[data-ja-key]')) {
    const key = el.getAttribute('data-ja-key');
    const type = (el.getAttribute('type') || el.tagName).toLowerCase();
    if (type === 'radio' || (type === 'checkbox' && el.hasAttribute('data-ja-option'))) {
      if (!(key in out)) out[key] = null;
      if (el.checked) out[key] = out[key] ? out[key] + '; ' + el.getAttribute('data-ja-option')
                                          : el.getAttribute('data-ja-option');
      continue;
    }
    if (type === 'checkbox') { out[key] = el.checked ? 'checked' : null; continue; }
    if (el.tagName === 'SELECT') {
      out[key] = el.value ? clean(el.options[el.selectedIndex]?.text) : null; continue;
    }
    if (type === 'file') { out[key] = el.files && el.files.length ? el.files[0].name : null; continue; }
    if (el.getAttribute('role') === 'combobox') {
      let node = el.parentElement, shown = null;
      for (let i = 0; i < 5 && node && !shown; i++, node = node.parentElement) {
        shown = node.querySelector('[class*="singleValue"],[class*="single-value"],[class*="multi-value__label"]');
      }
      out[key] = shown ? clean(shown.textContent) : (el.value || null);
      continue;
    }
    out[key] = el.value || null;
  }
  return out;
}
"""

_ERRORS_JS = r"""
(root) => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const seen = new Set();
  for (const el of root.querySelectorAll('[role="alert"], .error, .field-error, .error-message, ' +
                                          '[class*="error-message"], [class*="helper-text--error"]')) {
    const st = getComputedStyle(el);
    if (st.display === 'none' || st.visibility === 'hidden') continue;
    const t = clean(el.textContent);
    if (t && t.length < 300) seen.add(t);
  }
  return Array.from(seen);
}
"""


def inspect_form(root: Locator, hints: dict[str, str] | None = None) -> list[FormField]:
    """Enumerate the fields inside ``root`` (a form or container locator)."""
    try:
        raw: list[dict[str, Any]] = root.evaluate(_INSPECT_JS)
    except Exception as exc:  # Playwright raises generic Error subclasses
        raise FormInspectionError(f"Could not inspect the application form: {exc}") from exc
    hints = hints or {}
    fields: list[FormField] = []
    for item in raw:
        hint = hints.get(item["key"]) or (hints.get(item["name"]) if item.get("name") else None)
        try:
            kind = FieldKind(item["kind"])
        except ValueError:
            kind = FieldKind.UNKNOWN
        label = item["label"] or item.get("name") or item["key"]
        fields.append(
            FormField(
                key=item["key"],
                label=label,
                kind=kind,
                required=bool(item["required"]),
                options=[o for o in item.get("options") or [] if o],
                element_id=item.get("element_id"),
                name=item.get("name"),
                placeholder=item.get("placeholder"),
                hint_category=hint,
                current_value=item.get("current_value"),
            )
        )
    log.info(
        "form_inspected",
        fields=len(fields),
        unlabeled=sum(1 for f in fields if f.label in (f.key, f.name)),
    )
    for f in fields:
        log.debug(
            "form_field",
            key=f.key,
            label=f.label,
            kind=f.kind,
            required=f.required,
            options=len(f.options),
            hint=f.hint_category,
        )
    return fields


def read_values(root: Locator) -> dict[str, str | None]:
    return root.evaluate(_READ_JS)


def visible_errors(root: Locator) -> list[str]:
    return root.evaluate(_ERRORS_JS)
