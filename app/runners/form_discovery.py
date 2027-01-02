"""Read-only structured form discovery & reviewable draft workflow suggestions.

Safety guarantees:
- Strictly READ-ONLY: inspects DOM structure without filling, clicking, or submitting forms.
- Enforces approved origin + path prefix allowlist and NetworkPolicyMode.READONLY_INSPECTION.
- Never hardcodes credentials: password inputs emit ``secret_ref: "APP_PASSWORD"`` placeholders.
- Never invents undocumented business requirements: draft workflows explicitly include
  ``unresolved_questions`` reminding the tester to define real expected behavior.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urljoin, urlparse

from app.policy.network_policy import NetworkPolicyMode
from app.runners.browser import _install_scope_guard
from app.runners.contracts import ConsoleOrNetworkEvent
from app.runners.policy_adapter import is_url_in_scope, sanitize_route

FORM_DISCOVERY_SCRIPT = r"""() => {
  const isVisible = (el) => {
    const s = window.getComputedStyle(el);
    if (!s || s.display === 'none' || s.visibility === 'hidden' || s.opacity === '0') return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const escAttr = (val) => String(val).replace(/\\/g, '\\\\').replace(/"/g, '\\"');
  const isUnique = (sel) => {
    try { return document.querySelectorAll(sel).length === 1; } catch (_e) { return false; }
  };
  const cssSelector = (el) => {
    if (!el || !el.tagName) return '';
    const tag = el.tagName.toLowerCase();
    if (el.id) {
      const idSel = `${tag}#${CSS.escape(el.id)}`;
      if (isUnique(idSel)) return idSel;
    }
    const tid = el.getAttribute('data-testid');
    if (tid) {
      const tidSel = `[data-testid="${escAttr(tid)}"]`;
      if (isUnique(tidSel)) return tidSel;
    }
    const name = el.getAttribute('name');
    if (name) {
      const nameSel = `${tag}[name="${escAttr(name)}"]`;
      if (isUnique(nameSel)) return nameSel;
    }
    const parts = [];
    let cur = el;
    for (let d = 0; cur && cur.nodeType === 1 && cur !== document.body && d < 4; d++) {
      const cTag = cur.tagName.toLowerCase();
      if (cur.id) {
        parts.unshift(`${cTag}#${CSS.escape(cur.id)}`);
        const cand = parts.join(' > ');
        if (isUnique(cand)) return cand;
      } else {
        const same = cur.parentElement
          ? Array.from(cur.parentElement.children).filter(c => c.tagName === cur.tagName)
          : [];
        const nth = same.length > 1 ? `:nth-of-type(${same.indexOf(cur) + 1})` : '';
        parts.unshift(`${cTag}${nth}`);
        const cand = parts.join(' > ');
        if (isUnique(cand)) return cand;
      }
      cur = cur.parentElement;
    }
    return parts.length ? parts.join(' > ') : tag;
  };
  const labelFor = (el) => {
    const aria = el.getAttribute('aria-label');
    if (aria && aria.trim()) return aria.trim();
    const lby = el.getAttribute('aria-labelledby');
    if (lby) {
      const t = document.getElementById(lby);
      if (t && t.innerText) return t.innerText.trim();
    }
    if (el.id) {
      const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lbl && lbl.innerText) return lbl.innerText.trim();
    }
    const parent = el.closest('label');
    if (parent && parent.innerText) return parent.innerText.trim();
    return '';
  };

  const forms = [];
  const rawForms = Array.from(document.querySelectorAll('form')).slice(0, 20);
  rawForms.forEach((form, idx) => {
    const fields = [];
    const inputs = Array.from(form.querySelectorAll('input,select,textarea')).slice(0, 40);
    for (const el of inputs) {
      const tag = el.tagName.toLowerCase();
      const inputType = (el.getAttribute('type') || (tag === 'select' ? 'select' : tag)).toLowerCase();
      if (['hidden', 'submit', 'button', 'reset', 'image'].includes(inputType)) continue;
      const accessible = labelFor(el);
      const placeholder = (el.getAttribute('placeholder') || '').trim();
      const opts = tag === 'select'
        ? Array.from(el.querySelectorAll('option')).slice(0, 30).map(o => ({
            value: (o.getAttribute('value') ?? o.innerText ?? '').trim().slice(0, 120),
            text: (o.innerText || '').trim().slice(0, 120),
          }))
        : [];
      fields.push({
        tag,
        type: inputType,
        name: (el.getAttribute('name') || '').slice(0, 120),
        id: (el.getAttribute('id') || '').slice(0, 120),
        accessible_name: (accessible || '').slice(0, 160),
        placeholder: placeholder.slice(0, 160),
        selector: cssSelector(el),
        required: el.hasAttribute('required') || el.getAttribute('aria-required') === 'true',
        min: el.getAttribute('min'),
        max: el.getAttribute('max'),
        minlength: el.getAttribute('minlength'),
        maxlength: el.getAttribute('maxlength'),
        pattern: el.getAttribute('pattern'),
        visible: isVisible(el),
        options: opts,
      });
    }
    const buttons = Array.from(
      form.querySelectorAll('button,input[type="submit"],input[type="button"]')
    ).slice(0, 15).map(btn => ({
      tag: btn.tagName.toLowerCase(),
      type: (btn.getAttribute('type') || 'submit').toLowerCase(),
      name: (btn.getAttribute('name') || '').slice(0, 120),
      text: (btn.innerText || btn.getAttribute('value') || btn.getAttribute('aria-label') || '').trim().slice(0, 120),
      selector: cssSelector(btn),
      visible: isVisible(btn),
    }));
    forms.push({
      index: idx,
      id: (form.getAttribute('id') || '').slice(0, 120),
      name: (form.getAttribute('name') || '').slice(0, 120),
      method: (form.getAttribute('method') || 'GET').toUpperCase(),
      action: (form.getAttribute('action') || '').slice(0, 300),
      enctype: (form.getAttribute('enctype') || '').slice(0, 100),
      fields,
      buttons,
    });
  });

  // Also collect standalone visible interactive controls outside <form>
  const standaloneLinks = Array.from(document.querySelectorAll('a[href]'))
    .filter(isVisible)
    .slice(0, 40)
    .map(a => ({
      text: (a.innerText || a.getAttribute('aria-label') || '').trim().slice(0, 100),
      href: (a.getAttribute('href') || '').slice(0, 300),
      selector: cssSelector(a),
    }));

  return {
    title: (document.title || '').slice(0, 200),
    url: window.location.href,
    forms,
    links: standaloneLinks,
  };
}"""


def _safe_relative_path(raw_action: str, page_url: str) -> str:
    base_parsed = urlparse(page_url)
    base_path = base_parsed.path or "/"
    action = (raw_action or "").strip()
    if not action:
        return base_path if base_path.startswith("/") else "/"
    resolved = urljoin(page_url, action)
    rp = urlparse(resolved)
    if rp.netloc and base_parsed.netloc and rp.netloc.lower() != base_parsed.netloc.lower():
        return ""
    path = rp.path or "/"
    if not path.startswith("/") or path.startswith("//") or "://" in path:
        return ""
    return path


def _field_to_locator(field: dict[str, Any]) -> dict[str, Any]:
    accessible = str(field.get("accessible_name") or "").strip()
    if accessible:
        return {"by": "label", "value": accessible[:120], "exact": False}
    sel = str(field.get("selector") or "").strip()
    if sel:
        return {"by": "css", "value": sel[:240]}
    name = str(field.get("name") or "").strip()
    if name:
        return {"by": "css", "value": f'[name="{name}"]'}
    return {"by": "css", "value": str(field.get("tag") or "input")}


def _button_to_locator(btn: dict[str, Any]) -> dict[str, Any]:
    txt = str(btn.get("text") or "").strip()
    if txt:
        return {"by": "role", "role": "button", "value": txt[:120], "exact": False}
    return {"by": "css", "value": str(btn.get("selector") or 'button[type="submit"]')}


def _sample_value_for_field(field: dict[str, Any]) -> str:
    ftype = str(field.get("type") or "text").lower()
    if ftype == "email":
        return "tester@example.com"
    if ftype == "number":
        lo = field.get("min")
        if lo is not None and str(lo).strip() != "":
            return str(lo).strip()
        return "1"
    if ftype == "select":
        opts = field.get("options") or []
        if opts:
            return str(opts[0].get("value") or "")
        return ""
    if ftype == "url":
        return "https://example.com"
    if ftype == "date":
        return "2027-01-15"
    label = (str(field.get("accessible_name") or field.get("name") or "sample")).strip()
    safe_lbl = re.sub(r"[^a-zA-Z0-9 ]+", "", label)[:24].strip() or "sample"
    return f"test {safe_lbl.lower()}"


def suggest_draft_workflows(
    forms: list[dict[str, Any]],
    *,
    page_url: str,
) -> list[dict[str, Any]]:
    """Build reviewable draft ActionPlan suggestions from read-only discovered forms.

    These suggestions are NEVER executed automatically and ALWAYS require explicit human
    review, approval, and confirmation of expected outcomes.
    """
    parsed_page = urlparse(page_url)
    page_path = parsed_page.path or "/"
    if not page_path.startswith("/") or page_path.startswith("//"):
        page_path = "/"

    suggestions: list[dict[str, Any]] = []
    for form in forms:
        fields = [f for f in (form.get("fields") or []) if f.get("visible", True)]
        buttons = [b for b in (form.get("buttons") or []) if b.get("visible", True)]
        if not fields:
            continue

        method = str(form.get("method") or "GET").upper()
        action_path = _safe_relative_path(str(form.get("action") or ""), page_url)
        has_password = any(str(f.get("type") or "").lower() == "password" for f in fields)
        form_label = (
            str(form.get("name") or form.get("id") or "").strip()
            or (str(buttons[0].get("text") or "").strip() if buttons else "")
            or f"Form #{int(form.get('index', 0)) + 1}"
        )

        steps: list[dict[str, Any]] = [{"action": "navigate", "path": page_path}]
        unresolved: list[str] = [
            "Confirm the real expected outcome after submitting this form (no business requirement was inferred).",
        ]

        for f in fields:
            ftype = str(f.get("type") or "text").lower()
            loc = _field_to_locator(f)
            if ftype == "checkbox":
                steps.append({"action": "check", "locator": loc, "is_mutation": True})
            elif ftype == "select":
                val = _sample_value_for_field(f)
                if val:
                    steps.append(
                        {"action": "select", "locator": loc, "value": val, "is_mutation": True}
                    )
            elif ftype == "password":
                steps.append(
                    {
                        "action": "fill",
                        "locator": loc,
                        "secret_ref": "APP_PASSWORD",
                        "is_mutation": True,
                    }
                )
                unresolved.append(
                    "Supply APP_PASSWORD strictly at runtime via environment/secret input — never hardcode credentials."
                )
            elif ftype == "radio":
                continue
            else:
                steps.append(
                    {
                        "action": "fill",
                        "locator": loc,
                        "value": _sample_value_for_field(f),
                        "is_mutation": True,
                    }
                )

        if buttons:
            steps.append(
                {
                    "action": "click",
                    "locator": _button_to_locator(buttons[0]),
                    "is_mutation": method in {"POST", "PUT", "PATCH", "DELETE"},
                }
            )
            if action_path and method in {"GET", "POST"}:
                steps.append(
                    {
                        "action": "assert_network_status",
                        "http_method": method,
                        "path_pattern": action_path,
                        "expected_status": 200,
                    }
                )
                unresolved.append(
                    f"Verify expected HTTP status code for {method} {action_path} (placeholder 200 may be 201/302/303)."
                )
        else:
            unresolved.append("No visible submit button detected inside this <form>.")

        suggestions.append(
            {
                "title": f"Draft: {form_label} ({method} {action_path or page_path})",
                "requires_approval": True,
                "allow_mutations": method in {"POST", "PUT", "PATCH", "DELETE"} or has_password,
                "is_login_form": has_password,
                "unresolved_questions": unresolved,
                "plan": {
                    "schema_version": 1,
                    "adapter": "web",
                    "name": f"Draft: {form_label}",
                    "allow_mutations": True,
                    "steps": steps,
                },
            }
        )
    return suggestions


def discover_forms_on_page(
    *,
    url: str,
    allowed_origins: list[str],
    allowed_paths: list[str] | None = None,
    storage_state: dict[str, Any] | None = None,
    timeout_ms: int = 25_000,
    headless: bool = True,
) -> dict[str, Any]:
    """Navigate read-only to one approved URL and extract structured form metadata + draft plans."""
    if not is_url_in_scope(url, allowed_origins=allowed_origins, allowed_paths=allowed_paths):
        raise ValueError("Discovery URL is outside the approved environment scope.")

    from playwright.sync_api import sync_playwright

    events: list[ConsoleOrNetworkEvent] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        ctx_kwargs: dict[str, Any] = {
            "viewport": {"width": 1440, "height": 900},
            "accept_downloads": False,
            "service_workers": "block",
        }
        if storage_state is not None:
            ctx_kwargs["storage_state"] = storage_state
        context = browser.new_context(**ctx_kwargs)
        try:
            _install_scope_guard(
                context,
                allowed_origins=allowed_origins,
                allowed_paths=allowed_paths,
                events=events,
                policy_mode=NetworkPolicyMode.READONLY_INSPECTION,
            )
            page = context.new_page()
            page.on("popup", lambda pop: pop.close())
            page.goto(url, wait_until="load", timeout=timeout_ms)
            page.wait_for_timeout(150)
            if not is_url_in_scope(
                page.url, allowed_origins=allowed_origins, allowed_paths=allowed_paths
            ):
                raise ValueError("Page redirected outside approved environment scope.")
            raw = page.evaluate(FORM_DISCOVERY_SCRIPT) or {}
            sanitized_url = sanitize_route(page.url)
            forms = raw.get("forms") or []
            for f in forms:
                f["action_path"] = _safe_relative_path(str(f.get("action") or ""), page.url)
            suggestions = suggest_draft_workflows(forms, page_url=page.url)
            return {
                "route": sanitized_url,
                "title": str(raw.get("title") or "")[:200],
                "forms": forms,
                "links": raw.get("links") or [],
                "suggested_workflows": suggestions,
                "blocked_operations": [
                    {"kind": e.kind, "message": e.message, "route": e.route}
                    for e in events
                    if e.kind in {"policy_blocked", "scope_blocked"}
                ],
            }
        finally:
            context.close()
            browser.close()
