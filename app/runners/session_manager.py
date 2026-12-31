"""Persistent single-context Playwright browser session manager (SRS v2.0 RC Priority 1).

Runs Playwright strictly inside one dedicated worker thread so a human tester can:
- Launch an authorized website (headed Chromium by default, or headless for automated tests)
- Authenticate manually using an approved test account (no cookies saved to disk)
- Navigate freely inside the approved origin/path scope
- Capture DOM/screenshot, scan text & UI, and run non-submitting field checks on the current page
- Close the browser explicitly and release all Chromium memory

Enforces:
- Single active session at a time (8 GB RAM target)
- _install_scope_guard (origin/path allowlist, pre-DNS 3xx redirect abort, popup/download/SW block)
- Idle timeout auto-cleanup and atexit shutdown teardown
- Password fields are never read for values (only metadata)
"""

from __future__ import annotations

import atexit
import contextlib
import queue
import threading
import time
from dataclasses import dataclass
from typing import Any

from app.inspections.input_cases import FieldTestCase
from app.policy.redaction import redact_text
from app.runners.browser import _attach_listeners, _install_scope_guard
from app.runners.browser_inspect import READ_ONLY_INSPECT_SCRIPT, summarize_inventory
from app.runners.contracts import ConsoleOrNetworkEvent
from app.runners.policy_adapter import is_url_in_scope, sanitize_route
from app.runners.screenshot_privacy import DEFAULT_MASK_COLOR, capture_masked_screenshot
from app.runners.ui_runner import PHASE3_SCAN_SCRIPT


@dataclass
class _SessionCmd:
    action: str
    payload: dict[str, Any]
    reply: queue.Queue[tuple[bool, Any]]


class PersistentBrowserSession:
    """Thread-isolated persistent Playwright Chromium context."""

    def __init__(
        self,
        *,
        session_id: str,
        project_id: str,
        start_url: str,
        allowed_origins: list[str],
        allowed_paths: list[str] | None,
        viewport_width: int = 1440,
        viewport_height: int = 900,
        headless: bool = False,
        idle_timeout_seconds: int = 900,
        storage_state: dict[str, Any] | None = None,
    ) -> None:
        if not is_url_in_scope(
            start_url, allowed_origins=allowed_origins, allowed_paths=allowed_paths
        ):
            raise ValueError("Start URL is outside the approved environment scope.")

        self.session_id = session_id
        self.project_id = project_id
        self.start_url = start_url
        self.allowed_origins = list(allowed_origins)
        self.allowed_paths = list(allowed_paths) if allowed_paths else None
        self.viewport_width = viewport_width
        self.viewport_height = viewport_height
        self.headless = headless
        self.idle_timeout_seconds = max(60, idle_timeout_seconds)
        self._initial_storage_state = storage_state

        self._cmds: queue.Queue[_SessionCmd] = queue.Queue()
        self._ready = threading.Event()
        self._startup_error: str | None = None
        self._stopped = threading.Event()
        self.started_at = time.monotonic()
        self.last_activity = self.started_at
        self.current_url = ""
        self.page_title = ""
        self.events: list[ConsoleOrNetworkEvent] = []

        self._thread = threading.Thread(
            target=self._run_loop, name=f"pw-sess-{session_id[:8]}", daemon=True
        )
        self._thread.start()
        if not self._ready.wait(timeout=30.0):
            self.stop()
            raise RuntimeError("Timed out starting persistent Chromium browser session.")
        if self._startup_error is not None:
            raise RuntimeError(self._startup_error)

    @property
    def is_alive(self) -> bool:
        return not self._stopped.is_set() and self._thread.is_alive()

    def _run_loop(self) -> None:
        from playwright.sync_api import sync_playwright

        pw = None
        browser = None
        context = None
        try:
            pw = sync_playwright().start()
            browser = pw.chromium.launch(headless=self.headless)
            ctx_kwargs: dict[str, Any] = {
                "viewport": {"width": self.viewport_width, "height": self.viewport_height},
                "accept_downloads": False,
                "service_workers": "block",
            }
            if self._initial_storage_state is not None:
                ctx_kwargs["storage_state"] = self._initial_storage_state
            context = browser.new_context(**ctx_kwargs)
            _install_scope_guard(
                context,
                allowed_origins=self.allowed_origins,
                allowed_paths=self.allowed_paths,
                events=self.events,
            )
            page = context.new_page()
            page.on("popup", lambda pop: pop.close())
            _attach_listeners(page, self.events)
            page.goto(self.start_url, wait_until="load", timeout=30_000)
            self.current_url = sanitize_route(page.url)
            self.page_title = (page.title() or "")[:200]
            self._ready.set()

            while not self._stopped.is_set():
                if (time.monotonic() - self.last_activity) > self.idle_timeout_seconds:
                    break
                try:
                    cmd = self._cmds.get_nowait()
                except queue.Empty:
                    # Yield to Playwright's sync event loop so route/redirect/popup handlers
                    # fire promptly during manual human browsing & login (prevents infinite loading!).
                    if not page.is_closed():
                        with contextlib.suppress(Exception):
                            page.wait_for_timeout(50)
                    else:
                        time.sleep(0.05)
                    continue

                self.last_activity = time.monotonic()
                if cmd.action == "stop":
                    cmd.reply.put((True, {"stopped": True}))
                    break
                try:
                    if page.is_closed():
                        raise RuntimeError("Browser tab was closed by the operator.")
                    self.current_url = sanitize_route(page.url)
                    self.page_title = (page.title() or "")[:200]

                    if cmd.action == "status":
                        cmd.reply.put(
                            (
                                True,
                                {
                                    "session_id": self.session_id,
                                    "alive": True,
                                    "route": self.current_url,
                                    "title": self.page_title,
                                    "viewport": f"{self.viewport_width}x{self.viewport_height}",
                                    "headless": self.headless,
                                    "events_count": len(self.events),
                                    "idle_seconds": round(time.monotonic() - self.last_activity, 1),
                                    "idle_timeout_seconds": self.idle_timeout_seconds,
                                },
                            )
                        )
                    elif cmd.action == "navigate":
                        target = str(cmd.payload["url"])
                        if not is_url_in_scope(
                            target,
                            allowed_origins=self.allowed_origins,
                            allowed_paths=self.allowed_paths,
                        ):
                            raise ValueError(
                                "Navigation target is outside the approved environment scope."
                            )
                        try:
                            page.goto(target, wait_until="load", timeout=30_000)
                        except Exception as nav_exc:
                            msg = str(nav_exc)
                            if (
                                "chrome-error://" in msg
                                or "interrupted by another navigation" in msg
                            ):
                                page.wait_for_timeout(300)
                                if sanitize_route(page.url) != sanitize_route(target):
                                    page.goto(target, wait_until="load", timeout=30_000)
                                else:
                                    with contextlib.suppress(Exception):
                                        page.wait_for_load_state("load", timeout=10_000)
                            else:
                                raise
                        page.wait_for_timeout(150)
                        self.current_url = sanitize_route(page.url)
                        self.page_title = (page.title() or "")[:200]
                        cmd.reply.put((True, {"route": self.current_url, "title": self.page_title}))
                    elif cmd.action == "capture_current":
                        if not is_url_in_scope(
                            page.url,
                            allowed_origins=self.allowed_origins,
                            allowed_paths=self.allowed_paths,
                        ):
                            raise ValueError(
                                "Current page is outside the approved environment scope."
                            )
                        raw_inv = page.evaluate(READ_ONLY_INSPECT_SCRIPT)
                        inv = summarize_inventory(raw_inv)
                        inv["sanitized_url"] = self.current_url
                        shot, masked_count = capture_masked_screenshot(
                            page,
                            mask_enabled=bool(cmd.payload.get("mask_sensitive", True)),
                            selectors=cmd.payload.get("mask_selectors"),
                            full_page=True,
                            timeout_ms=30_000,
                            mask_color=str(cmd.payload.get("mask_color") or DEFAULT_MASK_COLOR),
                        )
                        ev_slice = list(self.events)
                        self.events.clear()
                        inv["masked_elements_count"] = masked_count
                        cmd.reply.put((True, (inv, shot, ev_slice)))
                    elif cmd.action == "scan_current":
                        if not is_url_in_scope(
                            page.url,
                            allowed_origins=self.allowed_origins,
                            allowed_paths=self.allowed_paths,
                        ):
                            raise ValueError(
                                "Current page is outside the approved environment scope."
                            )
                        raw_scan = page.evaluate(PHASE3_SCAN_SCRIPT)
                        shot, masked_count = capture_masked_screenshot(
                            page,
                            mask_enabled=bool(cmd.payload.get("mask_sensitive", True)),
                            selectors=cmd.payload.get("mask_selectors"),
                            full_page=True,
                            timeout_ms=30_000,
                            mask_color=str(cmd.payload.get("mask_color") or DEFAULT_MASK_COLOR),
                        )
                        cmd.reply.put(
                            (
                                True,
                                {
                                    "route": self.current_url,
                                    "viewport": f"{self.viewport_width}x{self.viewport_height}",
                                    "title": raw_scan.get("title", self.page_title),
                                    "text_items": raw_scan.get("text_items", []),
                                    "layout": raw_scan.get("layout", {}),
                                    "screenshot_bytes": shot,
                                    "masked_elements_count": masked_count,
                                },
                            )
                        )
                    elif cmd.action == "export_storage_state":
                        if not is_url_in_scope(
                            page.url,
                            allowed_origins=self.allowed_origins,
                            allowed_paths=self.allowed_paths,
                        ):
                            raise ValueError(
                                "Current page is outside the approved environment scope."
                            )
                        state_snapshot = context.storage_state()
                        cmd.reply.put((True, state_snapshot))
                    elif cmd.action == "field_check":
                        if not is_url_in_scope(
                            page.url,
                            allowed_origins=self.allowed_origins,
                            allowed_paths=self.allowed_paths,
                        ):
                            raise ValueError(
                                "Current page is outside the approved environment scope."
                            )
                        sel = str(cmd.payload["field_selector"])
                        cases: list[FieldTestCase] = cmd.payload["cases"]
                        loc = page.locator(sel)
                        if loc.count() != 1:
                            raise ValueError(
                                f"Field selector '{sel}' matched {loc.count()} element(s) on current page (expected 1)."
                            )
                        outcomes: list[dict[str, Any]] = []
                        for tc in cases:
                            loc.fill("", timeout=15_000)
                            loc.fill(tc.value, timeout=15_000)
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
                                validity.get("maxLength")
                                if validity.get("maxLength") is not None
                                else -1
                            )
                            val_msg = str(validity.get("message") or "")
                            if (
                                tc.category == "boundary"
                                and tc.expected_valid is False
                                and max_attr > 0
                                and len(tc.value) > max_attr
                                and val_len <= max_attr
                            ):
                                actual_valid = False
                                val_msg = (
                                    f"Enforced via browser maxlength={max_attr} truncation "
                                    f"(accepted {val_len} chars)."
                                )
                            status = (
                                "candidate"
                                if tc.expected_valid is None
                                else ("pass" if actual_valid == tc.expected_valid else "fail")
                            )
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
                        cmd.reply.put((True, {"route": self.current_url, "outcomes": outcomes}))
                    else:
                        cmd.reply.put((False, f"Unsupported session command '{cmd.action}'."))
                except Exception as exc:
                    cmd.reply.put((False, redact_text(str(exc))[:300]))
        except Exception as exc:
            self._startup_error = redact_text(f"Failed to launch browser session: {exc}")[:300]
            self._ready.set()
        finally:
            self._stopped.set()
            with contextlib.suppress(Exception):
                if context is not None:
                    context.close()
            with contextlib.suppress(Exception):
                if browser is not None:
                    browser.close()
            with contextlib.suppress(Exception):
                if pw is not None:
                    pw.stop()

    def call(
        self, action: str, payload: dict[str, Any] | None = None, *, timeout: float = 45.0
    ) -> Any:
        if not self.is_alive:
            raise RuntimeError("Persistent browser session is no longer active.")
        reply: queue.Queue[tuple[bool, Any]] = queue.Queue(maxsize=1)
        self._cmds.put(_SessionCmd(action=action, payload=payload or {}, reply=reply))
        try:
            ok, data = reply.get(timeout=timeout)
        except queue.Empty as exc:
            raise RuntimeError(f"Browser session command '{action}' timed out.") from exc
        if not ok:
            raise ValueError(str(data))
        return data

    def stop(self) -> None:
        if not self._stopped.is_set():
            with contextlib.suppress(Exception):
                reply: queue.Queue[tuple[bool, Any]] = queue.Queue(maxsize=1)
                self._cmds.put(_SessionCmd(action="stop", payload={}, reply=reply))
                reply.get(timeout=5.0)
            self._stopped.set()
        if self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=8.0)


class BrowserSessionManager:
    """Global single-session manager enforcing 8 GB RAM safety and clean teardown."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active: PersistentBrowserSession | None = None

    def get(self, session_id: str, project_id: str) -> PersistentBrowserSession | None:
        with self._lock:
            sess = self._active
            if sess is None:
                return None
            if not sess.is_alive:
                self._active = None
                return None
            if sess.session_id != session_id or sess.project_id != project_id:
                return None
            return sess

    def start(self, **kwargs: Any) -> PersistentBrowserSession:
        with self._lock:
            if self._active is not None and self._active.is_alive:
                raise RuntimeError(
                    f"Browser session '{self._active.session_id}' is already live. Close it first."
                )
            self._active = None
            sess = PersistentBrowserSession(**kwargs)
            self._active = sess
            return sess

    def stop(self, session_id: str | None = None, project_id: str | None = None) -> bool:
        with self._lock:
            sess = self._active
            if sess is None:
                return False
            if session_id is not None and sess.session_id != session_id:
                return False
            if project_id is not None and sess.project_id != project_id:
                return False
            self._active = None
        sess.stop()
        return True

    def stop_all(self) -> None:
        self.stop()


session_manager = BrowserSessionManager()
atexit.register(session_manager.stop_all)
