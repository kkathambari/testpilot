"""Configurable screenshot masking for sensitive form fields and containers.

Uses Playwright's native compositor-level `mask` overlay so sensitive pixels are replaced
with a solid color before PNG encoding without mutating DOM values or page state.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

logger = logging.getLogger(__name__)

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
    raw = list(custom_selectors) if custom_selectors is not None else list(DEFAULT_SENSITIVE_SELECTORS)
    seen: set[str] = set()
    out: list[str] = []
    for item in raw:
        s = str(item).strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def collect_mask_locators(page: Any, selectors: Sequence[str] | None = None) -> tuple[list[Any], int]:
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
