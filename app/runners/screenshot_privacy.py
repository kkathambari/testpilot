"""Configurable screenshot masking for sensitive form fields and containers.

Uses Playwright's native compositor-level `mask` overlay so sensitive pixels are replaced
with a solid color before PNG encoding without mutating DOM values or page state.
"""

from __future__ import annotations

import io
import logging
import re
from collections.abc import Sequence
from typing import Any
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

_AUTH_ROUTE_RE = re.compile(
    r"(^|/)(login|signin|sign-in|auth|oauth|sso|reset-password|forgot-password|password|checkout|payment|billing|account|profile|settings|api-keys|tokens)(/|$)",
    re.IGNORECASE,
)
_SENSITIVE_TEXT_HINTS_RE = re.compile(
    r"(?i)(bearer\s+\S{8,}|api[_-]?key\s*[:=]|password\s*[:=]|card\s*number|cvv|ssn|pan\s+card|aadhaar)"
)

DEFAULT_SENSITIVE_SELECTORS: tuple[str, ...] = (
    'input[type="password"]',
    'input[name*="pass" i]',
    'input[name*="secret" i]',
    'input[name*="token" i]',
    'input[name*="api_key" i]',
    'input[name*="apikey" i]',
    'input[autocomplete="current-password"]',
    'input[autocomplete="new-password"]',
    'input[autocomplete="cc-number"]',
    'input[autocomplete="cc-csc"]',
    '[data-sensitive="true"]',
)

DEFAULT_MASK_COLOR = "#1f2937"


def resolve_sensitive_selectors(custom_selectors: Sequence[str] | None = None) -> list[str]:
    """Return deduplicated non-empty CSS selectors for screenshot masking."""
    raw = (
        list(custom_selectors)
        if custom_selectors is not None
        else list(DEFAULT_SENSITIVE_SELECTORS)
    )
    seen: set[str] = set()
    out: list[str] = []
    for item in raw:
        s = str(item).strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def collect_mask_locators(
    page: Any, selectors: Sequence[str] | None = None
) -> tuple[list[Any], int]:
    """Collect Playwright Locators for visible elements matching sensitive selectors.

    Invalid CSS selectors are skipped safely so a misconfigured custom selector cannot
    block evidence capture.
    """
    locators: list[Any] = []
    matched_count = 0
    for sel in resolve_sensitive_selectors(selectors):
        try:
            loc = page.locator(sel)
            cnt = int(loc.count())
            if cnt > 0:
                locators.append(loc)
                matched_count += cnt
        except Exception as exc:
            logger.warning("Skipping invalid screenshot mask selector %r: %s", sel, exc)
    return locators, matched_count


def capture_masked_screenshot(
    page: Any,
    *,
    mask_enabled: bool = True,
    selectors: Sequence[str] | None = None,
    full_page: bool = True,
    timeout_ms: int = 30_000,
    mask_color: str = DEFAULT_MASK_COLOR,
) -> tuple[bytes, int]:
    """Capture a PNG screenshot, optionally masking sensitive elements at compositor level."""
    kwargs: dict[str, Any] = {
        "type": "png",
        "full_page": full_page,
        "timeout": timeout_ms,
    }
    masked_count = 0
    if mask_enabled:
        locators, masked_count = collect_mask_locators(page, selectors)
        if locators:
            kwargs["mask"] = locators
            kwargs["mask_color"] = mask_color
    data = bytes(page.screenshot(**kwargs))
    return data, masked_count


def is_auth_like_route(url: str) -> bool:
    """Return True if URL path suggests login, payment, account, or secret-management screen."""
    path = urlparse(url or "").path or ""
    return _AUTH_ROUTE_RE.search(path) is not None


def apply_manual_masks(
    png_bytes: bytes,
    regions: Sequence[tuple[int, int, int, int]],
    *,
    color: str = DEFAULT_MASK_COLOR,
) -> bytes:
    """Apply explicit user-supplied rectangular masks (x1, y1, x2, y2) to a PNG image."""
    if not regions:
        return png_bytes
    from PIL import Image, ImageDraw

    img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    draw = ImageDraw.Draw(img)
    w, h = img.size
    for x1, y1, x2, y2 in regions:
        lx = max(0, min(w, int(min(x1, x2))))
        rx = max(0, min(w, int(max(x1, x2))))
        ty = max(0, min(h, int(min(y1, y2))))
        by = max(0, min(h, int(max(y1, y2))))
        if rx > lx and by > ty:
            draw.rectangle([lx, ty, rx, by], fill=color)
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def estimate_sensitive_evidence_warnings(
    *,
    url: str,
    masked_count: int = 0,
    mask_enabled: bool = True,
    visible_text_sample: str = "",
) -> list[str]:
    """Return honest heuristic privacy warnings before viewing or exporting screenshots.

    Note: This is NOT guaranteed PII detection — always preview evidence before sharing.
    """
    warnings: list[str] = []
    if is_auth_like_route(url):
        warnings.append(
            "Screenshot was captured on an authentication, account, or payment-like route. "
            "Preview carefully before exporting or sharing."
        )
    if not mask_enabled:
        warnings.append(
            "Sensitive field masking was disabled during capture. Visible inputs may contain secrets."
        )
    if masked_count > 0:
        warnings.append(
            f"{masked_count} sensitive element(s) were masked at capture time. "
            "Verify no unmasked values remain in adjacent labels, tooltips, or background tabs."
        )
    if visible_text_sample and _SENSITIVE_TEXT_HINTS_RE.search(visible_text_sample):
        warnings.append(
            "Page text contains credential- or payment-related keywords. Inspect screenshot before export."
        )
    warnings.append(
        "Limitation: Automated masking cannot detect arbitrary PII embedded in images, canvas, or custom widgets."
    )
    return warnings
