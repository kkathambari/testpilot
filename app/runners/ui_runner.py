"""Curated Playwright runners for Phase 3 text, layout, responsive & non-submitting field scans."""

from __future__ import annotations

from typing import Any

from app.inspections.input_cases import FieldTestCase
from app.policy.network_policy import NetworkPolicyMode
from app.runners.browser import _install_scope_guard
from app.runners.contracts import ConsoleOrNetworkEvent
from app.runners.policy_adapter import is_url_in_scope, sanitize_route
from app.runners.screenshot_privacy import DEFAULT_MASK_COLOR, capture_masked_screenshot

PHASE3_SCAN_SCRIPT = r"""() => {
  const isVisible = (el) => {
    const s = window.getComputedStyle(el);
    if (!s || s.display === 'none' || s.visibility === 'hidden' || s.opacity === '0') return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const escAttr = (val) => String(val).replace(/\\/g, '\\\\').replace(/"/g, '\\"');
  const isUnique = (sel) => {
    try {
      return document.querySelectorAll(sel).length === 1;
    } catch (_e) {
      return false;
    }
  };
  const safeClasses = (el) => {
    if (!el.classList || !el.classList.length) return [];
    const out = [];
    for (const c of Array.from(el.classList)) {
      if (c && /^[a-zA-Z_-][a-zA-Z0-9_-]*$/.test(c)) out.push(c);
      if (out.length >= 2) break;
    }
    return out;
  };
  const nthOfType = (el) => {
    if (!el.parentElement) return '';
    const sameTag = Array.from(el.parentElement.children).filter(ch => ch.tagName === el.tagName);
    if (sameTag.length <= 1) return '';
    return `:nth-of-type(${sameTag.indexOf(el) + 1})`;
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
    const classes = safeClasses(el);
    if (classes.length) {
      const clsSel = `${tag}.${classes.map(c => CSS.escape(c)).join('.')}`;
      if (isUnique(clsSel)) return clsSel;
    }
    // Build a minimal unique ancestor path (up to 4 levels)
    const parts = [];
    let cur = el;
    for (let depth = 0; cur && cur.nodeType === 1 && cur !== document.body && cur !== document.documentElement && depth < 5; depth++) {
      const cTag = cur.tagName.toLowerCase();
      if (cur.id) {
        const anchor = `${cTag}#${CSS.escape(cur.id)}`;
        parts.unshift(anchor);
        const cand = parts.join(' > ');
        if (isUnique(cand)) return cand;
      } else {
        const cCls = safeClasses(cur);
        const base = cCls.length ? `${cTag}.${cCls.map(c => CSS.escape(c)).join('.')}` : cTag;
        const seg = isUnique(base) ? base : `${base}${nthOfType(cur)}`;
        parts.unshift(seg);
        const cand = parts.join(' > ');
        if (isUnique(cand)) return cand;
      }
      cur = cur.parentElement;
    }
    return parts.length ? parts.join(' > ') : tag;
  };
  const labelFor = (el) => {
    const aria = el.getAttribute('aria-label');
    if (aria) return aria.trim();
    if (el.id) {
      const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lbl && lbl.innerText) return lbl.innerText.trim();
    }
    const parent = el.closest('label');
    if (parent && parent.innerText) return parent.innerText.trim();
    return '';
  };

  const textItems = [];
  const candidates = document.querySelectorAll('h1,h2,h3,h4,p,button,a,label,span,li,td,th');
  for (const el of Array.from(candidates).slice(0, 220)) {
    if (!isVisible(el)) continue;
    if (el.children.length > 0 && el.tagName !== 'P' && el.tagName !== 'BUTTON') continue;
    const txt = (el.innerText || '').trim();
    if (!txt) continue;
    textItems.push({
      text: txt.slice(0, 300),
      role: el.tagName.toLowerCase(),
      location: `${el.tagName.toLowerCase()}${el.id ? '#' + el.id : ''}`,
      selector: cssSelector(el),
    });
  }

  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const docEl = document.documentElement;
  const scrollWidth = Math.max(docEl.scrollWidth || 0, document.body ? document.body.scrollWidth : 0);
  const clientWidth = docEl.clientWidth || vw;

  const offViewportControls = [];
  const clippedElements = [];
  const clipTags = 'button,input,select,textarea,a,div,span,p,label,h1,h2,h3,h4,li,td,th';
  for (const el of Array.from(document.querySelectorAll(clipTags)).slice(0, 240)) {
    if (!isVisible(el)) continue;
    const r = el.getBoundingClientRect();
    const s = window.getComputedStyle(el);
    if (['BUTTON', 'INPUT', 'SELECT', 'TEXTAREA', 'A'].includes(el.tagName) && r.right > vw + 2) {
      offViewportControls.push({
        tag: el.tagName.toLowerCase(),
        selector: cssSelector(el),
        label: (labelFor(el) || el.innerText || el.getAttribute('name') || '').slice(0, 80),
        right: Math.round(r.right),
      });
    }
    const ovx = s.overflow === 'hidden' || s.overflowX === 'hidden' || s.textOverflow === 'ellipsis';
    const ovy = s.overflow === 'hidden' || s.overflowY === 'hidden';
    if (ovx && el.scrollWidth > el.clientWidth + 2) {
      clippedElements.push({
        tag: el.tagName.toLowerCase(),
        selector: cssSelector(el),
        axis: 'horizontal',
        text: (el.innerText || '').trim().slice(0, 80),
        scrollWidth: el.scrollWidth,
        clientWidth: el.clientWidth,
      });
    } else if (ovy && el.clientHeight > 0 && el.scrollHeight > el.clientHeight + 4) {
      clippedElements.push({
        tag: el.tagName.toLowerCase(),
        selector: cssSelector(el),
        axis: 'vertical',
        text: (el.innerText || '').trim().slice(0, 80),
        scrollHeight: el.scrollHeight,
        clientHeight: el.clientHeight,
      });
    }
  }

  // Detect overlapping or vertically misaligned visible buttons/interactive controls
  const overlappingControls = [];
  const misalignedControls = [];
  const ctrls = Array.from(document.querySelectorAll('button,a,input')).filter(isVisible).slice(0, 40);
  for (let i = 0; i < ctrls.length; i++) {
    const a = ctrls[i];
    const ra = a.getBoundingClientRect();
    for (let j = i + 1; j < ctrls.length; j++) {
      const b = ctrls[j];
      if (a.contains(b) || b.contains(a)) continue;
      const rb = b.getBoundingClientRect();
      const ix = Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left);
      const iy = Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top);
      const aLbl = (labelFor(a) || a.innerText || a.tagName).slice(0, 40);
      const bLbl = (labelFor(b) || b.innerText || b.tagName).slice(0, 40);
      if (ix > 4 && iy > 4) {
        overlappingControls.push({
          a_label: aLbl,
          b_label: bLbl,
          a_selector: cssSelector(a),
          overlap_px: Math.round(ix * iy),
        });
      } else if (a.tagName === 'BUTTON' && b.tagName === 'BUTTON' && a.parentElement === b.parentElement) {
        // Same-parent buttons in same horizontal band with >6px vertical offset
        const topDiff = Math.abs(Math.round(ra.top - rb.top));
        if (iy > 0 && topDiff > 6 && topDiff < 40) {
          misalignedControls.push({
            a_label: aLbl,
            b_label: bLbl,
            a_selector: cssSelector(a),
            delta_y: topDiff,
          });
        }
      }
    }
  }

  const brokenImages = Array.from(document.querySelectorAll('img'))
    .filter(el => el.complete && el.naturalWidth === 0)
    .slice(0, 40)
    .map(el => ({
      src: (el.getAttribute('src') || '').slice(0, 240),
      alt: (el.getAttribute('alt') || '').slice(0, 120),
      selector: cssSelector(el),
    }));

  const unlabeledInputs = Array.from(document.querySelectorAll('input,textarea,select'))
    .filter(el => isVisible(el) && !['hidden', 'submit', 'button'].includes((el.getAttribute('type') || '').toLowerCase()))
    .filter(el => !labelFor(el) && !(el.getAttribute('placeholder') || '').trim())
    .slice(0, 40)
    .map(el => ({
      tag: el.tagName.toLowerCase(),
      type: (el.getAttribute('type') || el.tagName).toLowerCase(),
      name: (el.getAttribute('name') || '').slice(0, 80),
      selector: cssSelector(el),
    }));

  // Accessibility structural snapshot (Phase 3 — deterministic, non-exhaustive WCAG helper)
  const htmlLang = (document.documentElement.getAttribute('lang') || '').trim();
  const a11yImages = Array.from(document.querySelectorAll('img')).slice(0, 60).map(el => ({
    src: (el.getAttribute('src') || '').slice(0, 240),
    alt: el.hasAttribute('alt') ? (el.getAttribute('alt') || '') : null,
    selector: cssSelector(el),
  }));
  const a11yInteractive = Array.from(document.querySelectorAll('button,a[href]'))
    .filter(isVisible)
    .slice(0, 60)
    .map(el => {
      const ariaLbl = (el.getAttribute('aria-label') || '').trim();
      const labelledBy = (el.getAttribute('aria-labelledby') || '').trim();
      const txt = (el.innerText || '').trim();
      const titleAttr = (el.getAttribute('title') || '').trim();
      const imgAlt = el.querySelector('img[alt]') ? (el.querySelector('img[alt]').getAttribute('alt') || '').trim() : '';
      return {
        tag: el.tagName.toLowerCase(),
        accessible_name: (ariaLbl || labelledBy || txt || titleAttr || imgAlt).slice(0, 120),
        selector: cssSelector(el),
      };
    });
  const a11yHeadings = Array.from(document.querySelectorAll('h1,h2,h3,h4,h5,h6'))
    .filter(isVisible)
    .slice(0, 40)
    .map(el => ({
      level: parseInt(el.tagName.slice(1), 10) || 0,
      text: (el.innerText || '').trim().slice(0, 80),
      selector: cssSelector(el),
    }));
  const idCounts = {};
  for (const el of Array.from(document.querySelectorAll('[id]')).slice(0, 200)) {
    const idVal = (el.getAttribute('id') || '').trim();
    if (idVal) idCounts[idVal] = (idCounts[idVal] || 0) + 1;
  }
  const duplicateIds = Object.keys(idCounts).filter(k => idCounts[k] > 1).slice(0, 30);
  const ariaRoles = Array.from(document.querySelectorAll('[role]'))
    .slice(0, 60)
    .map(el => ({
      role: (el.getAttribute('role') || '').trim(),
      selector: cssSelector(el),
    }));

  return {
    title: (document.title || '').slice(0, 200),
    text_items: textItems,
    layout: {
      viewport_width: vw,
      viewport_height: vh,
      scroll_width: scrollWidth,
      client_width: clientWidth,
      off_viewport_controls: offViewportControls,
      clipped_elements: clippedElements,
      overlapping_controls: overlappingControls,
      misaligned_controls: misalignedControls,
      broken_images: brokenImages,
      unlabeled_inputs: unlabeledInputs,
    },
    a11y: {
      html_lang: htmlLang,
      images: a11yImages,
      interactive_controls: a11yInteractive,
      headings: a11yHeadings,
      duplicate_ids: duplicateIds,
      aria_roles: ariaRoles,
    },
  };
}"""


def run_ui_scan(
    *,
    url: str,
    allowed_origins: list[str],
    allowed_paths: list[str] | None = None,
    viewports: list[tuple[int, int]] | None = None,
    timeout_ms: int = 30_000,
    mask_sensitive: bool = True,
    mask_selectors: list[str] | None = None,
    mask_color: str = DEFAULT_MASK_COLOR,
    storage_state: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Run read-only text + layout scan across one or more approved viewports."""
    if not is_url_in_scope(url, allowed_origins=allowed_origins, allowed_paths=allowed_paths):
        raise ValueError("Scan URL is outside the approved environment scope.")

    from playwright.sync_api import sync_playwright

    targets = viewports or [(1440, 900)]
    results: list[dict[str, Any]] = []
    events: list[ConsoleOrNetworkEvent] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            for vw, vh in targets:
                scan_ctx_kwargs: dict[str, Any] = {
                    "viewport": {"width": vw, "height": vh},
                    "accept_downloads": False,
                    "service_workers": "block",
                }
                if storage_state is not None:
                    scan_ctx_kwargs["storage_state"] = storage_state
                context = browser.new_context(**scan_ctx_kwargs)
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
                    page.wait_for_timeout(200)
                    raw = page.evaluate(PHASE3_SCAN_SCRIPT)
                    shot, masked_count = capture_masked_screenshot(
                        page,
                        mask_enabled=mask_sensitive,
                        selectors=mask_selectors,
                        full_page=True,
                        timeout_ms=timeout_ms,
                        mask_color=mask_color,
                    )
                    results.append(
                        {
                            "route": sanitize_route(page.url),
                            "viewport": f"{vw}x{vh}",
                            "title": raw.get("title", ""),
                            "text_items": raw.get("text_items", []),
                            "layout": raw.get("layout", {}),
                            "a11y": raw.get("a11y", {}),
                            "screenshot_bytes": shot,
                            "masked_elements_count": masked_count,
                        }
                    )
                finally:
                    context.close()
        finally:
            browser.close()
    return results


def run_field_validation_matrix(
    *,
    url: str,
    field_selector: str,
    cases: list[FieldTestCase],
    allowed_origins: list[str],
    allowed_paths: list[str] | None = None,
    allow_submit: bool = False,
    timeout_ms: int = 30_000,
    storage_state: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Run benign field-validation inputs strictly without submitting unless opt-in is enabled."""
    if allow_submit:
        raise ValueError(
            "Form submission is disabled in default field-matrix mode; use explicit workflow approval."
        )
    if not is_url_in_scope(url, allowed_origins=allowed_origins, allowed_paths=allowed_paths):
        raise ValueError("Field test URL is outside the approved environment scope.")

    from playwright.sync_api import sync_playwright

    outcomes: list[dict[str, Any]] = []
    events: list[ConsoleOrNetworkEvent] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        fm_ctx_kwargs: dict[str, Any] = {
            "viewport": {"width": 1440, "height": 900},
            "accept_downloads": False,
            "service_workers": "block",
        }
        if storage_state is not None:
            fm_ctx_kwargs["storage_state"] = storage_state
        context = browser.new_context(**fm_ctx_kwargs)
        try:
            _install_scope_guard(
                context, allowed_origins=allowed_origins, allowed_paths=allowed_paths, events=events
            )
            page = context.new_page()
            page.on("popup", lambda pop: pop.close())
            page.goto(url, wait_until="load", timeout=timeout_ms)
            loc = page.locator(field_selector)
            if loc.count() != 1:
                raise ValueError(
                    f"Field selector '{field_selector}' matched {loc.count()} elements (expected 1)."
                )

            for tc in cases:
                loc.fill("", timeout=timeout_ms)
                loc.fill(tc.value, timeout=timeout_ms)
                # Trigger HTML5 constraint validation WITHOUT submitting the form!
                validity = loc.evaluate(
                    """el => ({
                        valid: el.checkValidity(),
                        message: el.validationMessage || '',
                        valueLength: (el.value || '').length,
                        maxLength: el.maxLength
                    })"""
                )
                actual_valid = bool(validity.get("valid"))
                val_len = int(validity.get("valueLength") or 0)
                max_attr = int(
                    validity.get("maxLength") if validity.get("maxLength") is not None else -1
                )
                val_msg = str(validity.get("message") or "")
                # HTML5 maxlength enforces the limit by truncating input rather than marking checkValidity() false.
                if (
                    tc.category == "boundary"
                    and tc.expected_valid is False
                    and max_attr > 0
                    and len(tc.value) > max_attr
                    and val_len <= max_attr
                ):
                    actual_valid = False
                    val_msg = f"Enforced via browser maxlength={max_attr} truncation (accepted {val_len} chars)."
                if tc.expected_valid is None:
                    status = "candidate"
                else:
                    status = "pass" if actual_valid == tc.expected_valid else "fail"
                outcomes.append(
                    {
                        "case_id": tc.case_id,
                        "label": tc.label,
                        "category": tc.category,
                        "input_value": tc.value,
                        "expected_valid": tc.expected_valid,
                        "expected_source": tc.expected_source,
                        "actual_valid": actual_valid,
                        "validation_message": val_msg,
                        "actual_length": val_len,
                        "status": status,
                    }
                )
            return outcomes
        finally:
            context.close()
            browser.close()
