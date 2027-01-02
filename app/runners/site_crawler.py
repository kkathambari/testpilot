"""Bounded read-only supervised site crawler & deterministic page auditor.

Safety guarantees:
- Strictly read-only HTTP GET navigation via Playwright page.goto (never clicks buttons or submits forms).
- Enforces approved origin + path prefix allowlist on every URL and pre-DNS 3xx redirect aborts.
- Denies destructive, auth-terminating, mutation, and download links by keyword and extension.
- Bounded by max_pages (1..20) and per-page memory safeguard callback.
- Uses compositor-level screenshot masking and never logs cookies/tokens.
"""

from __future__ import annotations

import contextlib
import re
from collections import deque
from collections.abc import Callable
from typing import Any
from urllib.parse import urljoin, urlparse

from app.policy.network_policy import NetworkPolicyMode
from app.runners.browser import _attach_listeners, _install_scope_guard
from app.runners.contracts import ConsoleOrNetworkEvent
from app.runners.policy_adapter import is_url_in_scope, sanitize_route
from app.runners.screenshot_privacy import DEFAULT_MASK_COLOR, capture_masked_screenshot
from app.runners.ui_runner import PHASE3_SCAN_SCRIPT

MAX_CRAWL_PAGES_HARD = 20
_NON_HTML_EXTS = frozenset(
    {
        ".pdf",
        ".zip",
        ".rar",
        ".7z",
        ".tar",
        ".gz",
        ".csv",
        ".xlsx",
        ".xls",
        ".doc",
        ".docx",
        ".ppt",
        ".pptx",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".svg",
        ".webp",
        ".ico",
        ".bmp",
        ".mp4",
        ".mp3",
        ".wav",
        ".avi",
        ".mov",
        ".css",
        ".js",
        ".json",
        ".xml",
        ".txt",
        ".woff",
        ".woff2",
        ".ttf",
    }
)
_DENY_LINK_RE = re.compile(
    r"(^|[\s/_?&=-])("
    r"log[\s_-]?out|sign[\s_-]?out|delete|remove|destroy|drop|truncate|"
    r"deactivate|terminate|reset|revoke|purge|wipe|erase|"
    r"pay|payment|charge|refund|unsubscribe|cancel[\s_-]?account|"
    r"download|export|print"
    r")([\s/_?&=-]|$)",
    re.IGNORECASE,
)

_EXTRACT_LINKS_JS = r"""() => {
  const out = [];
  for (const a of Array.from(document.querySelectorAll('a[href]')).slice(0, 150)) {
    const href = (a.getAttribute('href') || '').trim();
    const text = (a.innerText || a.getAttribute('aria-label') || '').trim().slice(0, 100);
    if (href) out.push({ href, text });
  }
  return out;
}"""


def canonical_crawl_key(url: str) -> str:
    """Normalize URL to scheme://host/path without trailing slash, query secrets, or fragment."""
    parsed = urlparse(url)
    path = parsed.path or "/"
    if len(path) > 1:
        path = path.rstrip("/")
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}{path}"


def classify_link(
    raw_href: str,
    link_text: str,
    base_url: str,
    *,
    allowed_origins: list[str],
    allowed_paths: list[str] | None,
    visited: set[str],
) -> tuple[bool, str, str]:
    """Return (allowed, resolved_url_or_raw, reason).

    Pure helper so safety filtering is exhaustively unit-testable without a browser.
    """
    href = (raw_href or "").strip()
    if not href or href.startswith("#"):
        return False, href, "fragment_or_empty"
    low = href.lower()
    if low.startswith(("javascript:", "mailto:", "tel:", "data:", "blob:")):
        return False, href, "unsupported_scheme"

    resolved = urljoin(base_url, href)
    parsed = urlparse(resolved)
    if parsed.scheme.lower() not in {"http", "https"}:
        return False, sanitize_route(resolved) or href, "unsupported_scheme"

    clean_url = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}{parsed.path or '/'}"
    if not is_url_in_scope(clean_url, allowed_origins=allowed_origins, allowed_paths=allowed_paths):
        return False, clean_url, "out_of_scope"

    low_path = (parsed.path or "").lower()
    for ext in _NON_HTML_EXTS:
        if low_path.endswith(ext):
            return False, clean_url, "non_html_asset"

    if _DENY_LINK_RE.search(low_path) or _DENY_LINK_RE.search(link_text or ""):
        return False, clean_url, "denied_destructive_or_logout"

    key = canonical_crawl_key(clean_url)
    if key in visited:
        return False, clean_url, "already_visited"

    return True, clean_url, "ok"


def _looks_like_login_redirect(requested_url: str, final_url: str) -> bool:
    req_path = (urlparse(requested_url).path or "").lower()
    fin_path = (urlparse(final_url).path or "").lower()
    if any(tok in req_path for tok in ("/login", "/signin", "/sign-in")):
        return False
    return any(tok in fin_path for tok in ("/login", "/signin", "/sign-in"))


def run_read_only_site_crawl(
    *,
    start_url: str,
    allowed_origins: list[str],
    allowed_paths: list[str] | None = None,
    storage_state: dict[str, Any] | None = None,
    max_pages: int = 8,
    viewport: tuple[int, int] = (1440, 900),
    timeout_ms: int = 25_000,
    mask_sensitive: bool = True,
    mask_selectors: list[str] | None = None,
    mask_color: str = DEFAULT_MASK_COLOR,
    per_page_guard: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Perform a bounded BFS read-only crawl + deterministic DOM/text/layout audit."""
    if not is_url_in_scope(start_url, allowed_origins=allowed_origins, allowed_paths=allowed_paths):
        raise ValueError("Start URL is outside the approved environment scope.")

    limit = max(1, min(MAX_CRAWL_PAGES_HARD, int(max_pages)))
    from playwright.sync_api import sync_playwright

    queue: deque[str] = deque([sanitize_route(start_url)])
    visited: set[str] = set()
    queued_keys: set[str] = {canonical_crawl_key(start_url)}
    pages_out: list[dict[str, Any]] = []
    skipped_links: list[dict[str, str]] = []
    stopped_reason = "completed"
    events: list[ConsoleOrNetworkEvent] = []
    blocked_operations: list[dict[str, Any]] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx_kwargs: dict[str, Any] = {
            "viewport": {"width": viewport[0], "height": viewport[1]},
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
                policy_mode=NetworkPolicyMode.READONLY_DISCOVERY,
            )
            page = context.new_page()
            page.on("popup", lambda pop: pop.close())
            _attach_listeners(page, events)

            while queue:
                if len(pages_out) >= limit:
                    stopped_reason = "max_pages"
                    break
                if per_page_guard is not None:
                    try:
                        per_page_guard()
                    except Exception as exc:
                        stopped_reason = f"memory_limit:{type(exc).__name__}"
                        break

                target_url = queue.popleft()
                key = canonical_crawl_key(target_url)
                if key in visited:
                    continue
                visited.add(key)

                events.clear()
                error_msg = ""
                status_code: int | None = None
                try:
                    resp = page.goto(target_url, wait_until="load", timeout=timeout_ms)
                    page.wait_for_timeout(150)
                    status_code = int(resp.status) if resp is not None else None
                except Exception as exc:
                    error_msg = str(exc)[:200]
                    pages_out.append(
                        {
                            "route": sanitize_route(target_url),
                            "status_code": status_code,
                            "title": "",
                            "viewport": f"{viewport[0]}x{viewport[1]}",
                            "text_items": [],
                            "layout": {},
                            "a11y": {},
                            "screenshot_bytes": b"",
                            "masked_elements_count": 0,
                            "events": [
                                {
                                    "kind": e.kind,
                                    "message": e.message,
                                    "route": e.route,
                                    "status_code": e.status_code,
                                }
                                for e in events
                            ],
                            "error": error_msg,
                        }
                    )
                    continue

                final_route = sanitize_route(page.url)
                if not is_url_in_scope(
                    page.url, allowed_origins=allowed_origins, allowed_paths=allowed_paths
                ):
                    skipped_links.append({"url": final_route, "reason": "redirect_out_of_scope"})
                    continue

                if storage_state is not None and _looks_like_login_redirect(target_url, page.url):
                    stopped_reason = "auth_expired"
                    skipped_links.append({"url": final_route, "reason": "redirected_to_login"})
                    break

                raw_scan = page.evaluate(PHASE3_SCAN_SCRIPT)
                shot, masked_count = capture_masked_screenshot(
                    page,
                    mask_enabled=mask_sensitive,
                    selectors=mask_selectors,
                    full_page=True,
                    timeout_ms=timeout_ms,
                    mask_color=mask_color,
                )
                page_events: list[dict[str, Any]] = []
                for e in events:
                    ev_dict = {
                        "kind": e.kind,
                        "message": e.message,
                        "route": e.route,
                        "status_code": e.status_code,
                    }
                    if e.kind in {"policy_blocked", "scope_blocked"}:
                        if len(blocked_operations) < 200:
                            blocked_operations.append(ev_dict)
                    page_events.append(ev_dict)
                pages_out.append(
                    {
                        "route": final_route,
                        "status_code": status_code,
                        "title": str(raw_scan.get("title") or "")[:200],
                        "viewport": f"{viewport[0]}x{viewport[1]}",
                        "text_items": raw_scan.get("text_items") or [],
                        "layout": raw_scan.get("layout") or {},
                        "a11y": raw_scan.get("a11y") or {},
                        "screenshot_bytes": shot,
                        "masked_elements_count": masked_count,
                        "events": page_events,
                        "error": "",
                    }
                )

                raw_links: list[dict[str, Any]] = []
                with contextlib.suppress(Exception):
                    raw_links = page.evaluate(_EXTRACT_LINKS_JS) or []
                for lnk in raw_links:
                    ok, resolved, reason = classify_link(
                        str(lnk.get("href") or ""),
                        str(lnk.get("text") or ""),
                        page.url,
                        allowed_origins=allowed_origins,
                        allowed_paths=allowed_paths,
                        visited=visited,
                    )
                    if ok:
                        rkey = canonical_crawl_key(resolved)
                        if rkey not in queued_keys:
                            queued_keys.add(rkey)
                            queue.append(resolved)
                    elif reason not in {"already_visited", "fragment_or_empty"}:
                        if len(skipped_links) < 120:
                            skipped_links.append({"url": resolved[:240], "reason": reason})
        finally:
            context.close()
            browser.close()

    return {
        "pages": pages_out,
        "skipped_links": skipped_links,
        "blocked_operations": blocked_operations,
        "stopped_reason": stopped_reason,
    }
