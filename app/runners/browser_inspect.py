"""Curated read-only DOM inspector returning structured metadata (SRS v2.0 P2-03).

Uses a trusted, static, read-only JS snippet to collect visible control metadata ONLY.
Never dumps raw HTML, password values, cookies, tokens, or hidden input values.
"""

from __future__ import annotations

from typing import Any

# Static trusted read-only inspection script (never model-generated!).
READ_ONLY_INSPECT_SCRIPT = r"""() => {
  const isVisible = (el) => {
    const style = window.getComputedStyle(el);
    if (!style || style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };
  const labelFor = (el) => {
    const aria = el.getAttribute('aria-label');
    if (aria) return aria.trim().slice(0, 120);
    if (el.id) {
      const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lbl && lbl.innerText) return lbl.innerText.trim().slice(0, 120);
    }
    const parent = el.closest('label');
    if (parent && parent.innerText) return parent.innerText.trim().slice(0, 120);
    return (el.getAttribute('placeholder') || el.getAttribute('name') || '').trim().slice(0, 120);
  };
  const candidateLocator = (el, roleHint) => {
    const tid = el.getAttribute('data-testid');
    if (tid) return { by: 'test_id', value: tid };
    const lbl = labelFor(el);
    if (roleHint && lbl) return { by: 'role', role: roleHint, value: lbl };
    if (lbl) return { by: 'label', value: lbl };
    if (el.id) return { by: 'css', value: `#${el.id}` };
    return null;
  };

  const headings = Array.from(document.querySelectorAll('h1,h2,h3'))
    .filter(isVisible).slice(0, 30)
    .map(el => ({ tag: el.tagName.toLowerCase(), text: (el.innerText || '').trim().slice(0, 160) }));

  const inputs = Array.from(document.querySelectorAll('input,textarea,select'))
    .filter(el => isVisible(el) && (el.getAttribute('type') || '').toLowerCase() !== 'hidden')
    .slice(0, 60)
    .map(el => ({
      tag: el.tagName.toLowerCase(),
      type: (el.getAttribute('type') || el.tagName).toLowerCase(),
      name: (el.getAttribute('name') || '').slice(0, 80),
      label: labelFor(el),
      required: el.hasAttribute('required'),
      min: el.getAttribute('min'),
      max: el.getAttribute('max'),
      minlength: el.getAttribute('minlength'),
      maxlength: el.getAttribute('maxlength'),
      disabled: el.hasAttribute('disabled'),
      locator: candidateLocator(el, null),
    }));

  const buttons = Array.from(document.querySelectorAll('button,[role="button"],input[type="submit"]'))
    .filter(isVisible).slice(0, 40)
    .map(el => {
      const txt = (el.innerText || el.getAttribute('value') || el.getAttribute('aria-label') || '').trim().slice(0, 120);
      return { text: txt, disabled: el.hasAttribute('disabled'), locator: { by: 'role', role: 'button', value: txt } };
    });

  const links = Array.from(document.querySelectorAll('a[href]'))
    .filter(isVisible).slice(0, 50)
    .map(el => {
      const href = el.getAttribute('href') || '';
      const txt = (el.innerText || '').trim().slice(0, 120);
      return { text: txt, href: href.slice(0, 240), locator: { by: 'role', role: 'link', value: txt } };
    });

  const images = Array.from(document.querySelectorAll('img')).slice(0, 40).map(el => ({
    alt: (el.getAttribute('alt') || '').slice(0, 120),
    src: (el.getAttribute('src') || '').slice(0, 240),
    complete: el.complete,
    naturalWidth: el.naturalWidth,
    broken: el.complete && el.naturalWidth === 0,
  }));

  const visibleTextSample = (document.body ? document.body.innerText : '')
    .replace(/\s+/g, ' ').trim().slice(0, 2000);

  return {
    title: (document.title || '').slice(0, 200),
    url_path: window.location.pathname || '/',
    viewport: { width: window.innerWidth, height: window.innerHeight },
    headings,
    inputs,
    buttons,
    links,
    images,
    visible_text_sample: visibleTextSample,
  };
}"""


def summarize_inventory(raw: dict[str, Any]) -> dict[str, Any]:
    """Attach deterministic counts to the curated page inventory."""
    headings = list(raw.get("headings") or [])
    inputs = list(raw.get("inputs") or [])
    buttons = list(raw.get("buttons") or [])
    links = list(raw.get("links") or [])
    images = list(raw.get("images") or [])
    broken_images = [img for img in images if img.get("broken")]
    return {
        **raw,
        "counts": {
            "headings": len(headings),
            "inputs": len(inputs),
            "buttons": len(buttons),
            "links": len(links),
            "images": len(images),
            "broken_images": len(broken_images),
            "controls_total": len(inputs) + len(buttons) + len(links),
        },
    }
