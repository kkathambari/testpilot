"""Isolated Playwright Chromium browser runner (SRS v2.0 P2-01..P2-09).

Enforces:
- Dedicated ephemeral browser context (no personal cookies/profiles)
- Route interception denying origins/paths outside approved scope
- No popups, downloads, or service workers
- Sanitized console/page/network error capture (no raw headers/bodies/secrets)
- Bounded step/run timeouts, explicit cancel checks, and guaranteed cleanup
"""

from __future__ import annotations

import contextlib
import re
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

from app.policy.network_policy import (
    READONLY_INIT_SCRIPT,
    NetworkPolicyMode,
    evaluate_browser_request,
    is_readonly_mode,
)
from app.policy.redaction import redact_text
from app.runners.browser_inspect import READ_ONLY_INSPECT_SCRIPT, summarize_inventory
from app.runners.contracts import (
    ALLOWED_PRESS_KEYS,
    ActionPlan,
    ConsoleOrNetworkEvent,
    LocatorSpec,
    StepExecutionResult,
    WebActionStep,
    WorkflowRunResult,
    is_sensitive_var_name,
)
from app.runners.policy_adapter import is_url_in_scope, sanitize_route
from app.runners.screenshot_privacy import DEFAULT_MASK_COLOR, capture_masked_screenshot

_VAR_REF_RE = re.compile(r"\{\{vars\.([a-zA-Z][a-zA-Z0-9_]{0,63})\}\}")
_SECRET_VALUE_RE = re.compile(
    r"(^eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}|Bearer\s+[A-Za-z0-9._-]{12,}|"
    r"\b(?:sk|ghp|gho|glpat|AKIA)[A-Za-z0-9_-]{12,})",
    re.IGNORECASE,
)


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _substitute_vars(
    text: str | None, extracted_vars: dict[str, str]
) -> tuple[str | None, str | None]:
    """Replace {{vars.NAME}} strictly in-memory. Returns (result, missing_var_name)."""
    if text is None or "{{vars." not in text:
        return text, None
    missing: list[str] = []

    def _repl(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in extracted_vars:
            missing.append(name)
            return match.group(0)
        return extracted_vars[name]

    out = _VAR_REF_RE.sub(_repl, text)
    if missing:
        return out, missing[0]
    return out, None


def _matches_network_entry(
    entry: dict[str, Any],
    *,
    method: str,
    path_pattern: str,
    allowed_origins: list[str],
    allowed_paths: list[str] | None,
) -> bool:
    if str(entry.get("method") or "").upper() != method.upper():
        return False
    url = str(entry.get("url") or "")
    if not is_url_in_scope(url, allowed_origins=allowed_origins, allowed_paths=allowed_paths):
        return False
    parsed_path = urlparse(url).path or "/"
    pat = path_pattern.strip()
    if "*" in pat:
        rx = "^" + re.escape(pat).replace(r"\*", ".*") + "$"
        return bool(re.match(rx, parsed_path))
    return parsed_path == pat or parsed_path.startswith(pat) or pat in parsed_path


def check_playwright_available() -> tuple[bool, str]:
    try:
        from playwright.sync_api import sync_playwright  # noqa: F401

        return True, "Playwright Python package is installed."
    except Exception:
        return (
            False,
            "Playwright is not installed. Run: pip install playwright && playwright install chromium",
        )


def _resolve_locator(page: Any, spec: LocatorSpec) -> Any:
    if spec.by == "role":
        return page.get_by_role(spec.role, name=spec.value, exact=spec.exact)
    if spec.by == "label":
        return page.get_by_label(spec.value, exact=spec.exact)
    if spec.by == "test_id":
        return page.get_by_test_id(spec.value)
    return page.locator(spec.value)


def _attach_listeners(page: Any, events: list[ConsoleOrNetworkEvent]) -> None:
    def _on_console(msg: Any) -> None:
        if msg.type == "error":
            events.append(
                ConsoleOrNetworkEvent(
                    kind="console_error",
                    message=redact_text(str(msg.text))[:400],
                    route=sanitize_route(page.url),
                )
            )

    def _on_pageerror(err: Any) -> None:
        events.append(
            ConsoleOrNetworkEvent(
                kind="page_error",
                message=redact_text(str(err))[:400],
                route=sanitize_route(page.url),
            )
        )

    def _on_response(resp: Any) -> None:
        if resp.status >= 400:
            events.append(
                ConsoleOrNetworkEvent(
                    kind="network_error",
                    message=f"HTTP {resp.status}",
                    route=sanitize_route(resp.url),
                    status_code=int(resp.status),
                )
            )

    page.on("console", _on_console)
    page.on("pageerror", _on_pageerror)
    page.on("response", _on_response)


def _install_scope_guard(
    context: Any,
    *,
    allowed_origins: list[str],
    allowed_paths: list[str] | None,
    events: list[ConsoleOrNetworkEvent],
    policy_mode: NetworkPolicyMode = NetworkPolicyMode.AUTHORIZED_MUTATION,
) -> None:
    """Install fail-closed Playwright route, WebSocket, and optional read-only DOM guards."""
    if policy_mode in {
        NetworkPolicyMode.READONLY_DISCOVERY,
        NetworkPolicyMode.READONLY_INSPECTION,
    }:
        context.add_init_script(READONLY_INIT_SCRIPT)

    if is_readonly_mode(policy_mode) and hasattr(context, "route_web_socket"):

        def _ws_handler(ws_route: Any) -> None:
            ws_url = ""
            try:
                ws_url = str(getattr(ws_route, "url", "") or "")
            except Exception:
                ws_url = ""
            events.append(
                ConsoleOrNetworkEvent(
                    kind="policy_blocked",
                    message=f"Blocked WebSocket connection under '{policy_mode.value}' policy",
                    route=sanitize_route(ws_url),
                )
            )
            ws_route.close(code=1008, reason="Blocked by TestPilot read-only policy")

        try:
            context.route_web_socket("**/*", _ws_handler)
        except Exception as exc:
            events.append(
                ConsoleOrNetworkEvent(
                    kind="policy_blocked",
                    message=f"WebSocket route guard unavailable: {type(exc).__name__}",
                    route="",
                )
            )

    def _route_handler(route: Any) -> None:
        try:
            req = route.request
            req_url = str(req.url)
            req_method = str(getattr(req, "method", "GET") or "GET").upper()
            res_type = str(getattr(req, "resource_type", "") or "")
            post_data = None
            try:
                post_data = req.post_data
            except Exception:
                post_data = None
            req_headers = None
            try:
                req_headers = dict(req.headers or {})
            except Exception:
                req_headers = None

            decision = evaluate_browser_request(
                mode=policy_mode,
                url=req_url,
                method=req_method,
                resource_type=res_type,
                post_data=post_data,
                allowed_origins=allowed_origins,
                allowed_paths=allowed_paths,
                allow_form_submit=(policy_mode == NetworkPolicyMode.AUTHORIZED_MUTATION),
                headers=req_headers,
            )
            if not decision.allowed:
                events.append(
                    ConsoleOrNetworkEvent(
                        kind=decision.event_kind,
                        message=decision.reason,
                        route=sanitize_route(req_url),
                    )
                )
                route.abort("blockedbyclient")
                return

            if req.is_navigation_request():
                try:
                    api_resp = route.fetch(max_redirects=0)
                except Exception:
                    if is_readonly_mode(policy_mode):
                        events.append(
                            ConsoleOrNetworkEvent(
                                kind="policy_blocked",
                                message="Blocked navigation because redirect inspection failed closed",
                                route=sanitize_route(req_url),
                            )
                        )
                        route.abort("blockedbyclient")
                        return
                    route.continue_()
                    return
                if api_resp.status in {301, 302, 303, 307, 308}:
                    loc = str(api_resp.headers.get("location") or "")
                    if loc:
                        from urllib.parse import urljoin

                        resolved = urljoin(req_url, loc)
                        if not is_url_in_scope(
                            resolved, allowed_origins=allowed_origins, allowed_paths=allowed_paths
                        ):
                            events.append(
                                ConsoleOrNetworkEvent(
                                    kind="scope_blocked",
                                    message=f"Blocked out-of-scope redirect (HTTP {api_resp.status})",
                                    route=sanitize_route(resolved),
                                    status_code=api_resp.status,
                                )
                            )
                            route.abort("blockedbyclient")
                            return
                route.fulfill(response=api_resp)
                return
            route.continue_()
        except Exception:
            events.append(
                ConsoleOrNetworkEvent(
                    kind="policy_blocked",
                    message="Blocked request because scope guard failed closed",
                    route="",
                )
            )
            route.abort("blockedbyclient")

    context.route("**/*", _route_handler)


def capture_page_snapshot(
    *,
    url: str,
    allowed_origins: list[str],
    allowed_paths: list[str] | None = None,
    viewport_width: int = 1440,
    viewport_height: int = 900,
    timeout_ms: int = 30_000,
    headless: bool = True,
    mask_sensitive: bool = True,
    mask_selectors: list[str] | None = None,
    mask_color: str = DEFAULT_MASK_COLOR,
    storage_state: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], bytes, list[ConsoleOrNetworkEvent]]:
    """Open an isolated ephemeral Chromium context, capture one approved page, and close cleanly."""
    if not is_url_in_scope(url, allowed_origins=allowed_origins, allowed_paths=allowed_paths):
        raise ValueError("Requested URL is outside the approved environment scope.")

    from playwright.sync_api import sync_playwright

    events: list[ConsoleOrNetworkEvent] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        ctx_kwargs: dict[str, Any] = {
            "viewport": {"width": viewport_width, "height": viewport_height},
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
            page.on("popup", lambda popup: popup.close())
            _attach_listeners(page, events)
            try:
                page.goto(url, wait_until="load", timeout=timeout_ms)
            except Exception as exc:
                if any(ev.kind == "scope_blocked" for ev in events):
                    raise ValueError(
                        "Blocked redirect outside approved environment scope."
                    ) from exc
                raise ValueError(
                    f"Navigation failed safely: {redact_text(str(exc))[:180]}"
                ) from exc
            # Brief settle for seeded async fetch/console error listeners
            page.wait_for_timeout(300)
            if not is_url_in_scope(
                page.url, allowed_origins=allowed_origins, allowed_paths=allowed_paths
            ):
                raise ValueError("Page redirected outside approved environment scope.")
            raw_inv = page.evaluate(READ_ONLY_INSPECT_SCRIPT)
            inventory = summarize_inventory(raw_inv)
            inventory["sanitized_url"] = sanitize_route(page.url)
            screenshot, _masked = capture_masked_screenshot(
                page,
                mask_enabled=mask_sensitive,
                selectors=mask_selectors,
                full_page=True,
                timeout_ms=timeout_ms,
                mask_color=mask_color,
            )
            return inventory, screenshot, events
        finally:
            context.close()
            browser.close()


def _execute_step(
    page: Any,
    step: WebActionStep,
    *,
    base_origin: str,
    allowed_origins: list[str],
    allowed_paths: list[str] | None,
    default_timeout_ms: int,
    secrets: dict[str, str],
    extracted_vars: dict[str, str] | None = None,
    response_log: list[dict[str, Any]] | None = None,
    action_resp_cursor: int = 0,
    page_load_error: str = "",
) -> StepExecutionResult:
    from playwright.sync_api import TimeoutError as PwTimeoutError

    timeout = step.timeout_ms or default_timeout_ms
    t0 = time.monotonic()
    vars_store = extracted_vars if extracted_vars is not None else {}
    resp_entries = response_log if response_log is not None else []
    ts_utc = _utc_now_iso()

    def _finish(
        status: str,
        *,
        actual: str = "",
        expected: str = "",
        error_category: str = "",
        network_meta: dict[str, Any] | None = None,
    ) -> StepExecutionResult:
        try:
            cur_url = sanitize_route(page.url)
        except Exception:
            cur_url = ""
        return StepExecutionResult(
            step_index=0,
            action=step.action,
            status=status,
            actual=actual,
            expected=expected,
            error_category=error_category,
            duration_ms=int((time.monotonic() - t0) * 1000),
            current_url=cur_url,
            timestamp_utc=ts_utc,
            network_meta=network_meta,
        )

    # Resolve {{vars.NAME}} in memory only (no persistence or secret vars)
    step_path, miss = _substitute_vars(step.path, vars_store)
    if miss:
        return _finish(
            "blocked",
            actual=f"Missing extracted variable '{{{{vars.{miss}}}}}' referenced in path.",
            expected="Defined prior extract_text variable",
            error_category="runner",
        )
    step_value, miss = _substitute_vars(step.value, vars_store)
    if miss:
        return _finish(
            "blocked",
            actual=f"Missing extracted variable '{{{{vars.{miss}}}}}' referenced in value.",
            expected="Defined prior extract_text variable",
            error_category="runner",
        )
    step_expected, miss = _substitute_vars(step.expected, vars_store)
    if miss:
        return _finish(
            "blocked",
            actual=f"Missing extracted variable '{{{{vars.{miss}}}}}' referenced in expected.",
            expected="Defined prior extract_text variable",
            error_category="runner",
        )
    step_path_pattern, miss = _substitute_vars(step.path_pattern, vars_store)
    if miss:
        return _finish(
            "blocked",
            actual=f"Missing extracted variable '{{{{vars.{miss}}}}}' referenced in path_pattern.",
            expected="Defined prior extract_text variable",
            error_category="runner",
        )

    try:
        if step.action == "navigate":
            target = f"{base_origin.rstrip('/')}{step_path}"
            if not is_url_in_scope(
                target, allowed_origins=allowed_origins, allowed_paths=allowed_paths
            ):
                return _finish(
                    "blocked",
                    actual="Navigation blocked by environment scope policy.",
                    expected=step_path or "",
                    error_category="scope",
                )
            page.goto(target, wait_until="load", timeout=timeout)
            page.wait_for_timeout(200)
            if not is_url_in_scope(
                page.url, allowed_origins=allowed_origins, allowed_paths=allowed_paths
            ):
                return _finish(
                    "blocked",
                    actual="Redirected outside approved scope; aborted.",
                    expected=step_path or "",
                    error_category="scope",
                )
            return _finish(
                "pass",
                actual=sanitize_route(page.url),
                expected=step_path or "",
            )

        if step.action == "reload":
            page.reload(wait_until="load", timeout=timeout)
            page.wait_for_timeout(200)
            if not is_url_in_scope(
                page.url, allowed_origins=allowed_origins, allowed_paths=allowed_paths
            ):
                return _finish(
                    "blocked",
                    actual="Reload redirected outside approved scope; aborted.",
                    expected="Same approved origin",
                    error_category="scope",
                )
            return _finish(
                "pass",
                actual=f"Reloaded {sanitize_route(page.url)}",
                expected="Page reloads within scope",
            )

        if step.action == "assert_url":
            want = step_expected or step_path or ""
            actual_url = sanitize_route(page.url)
            ok = want in actual_url
            return _finish(
                "pass" if ok else "fail",
                actual=actual_url,
                expected=want,
                error_category="" if ok else "assertion",
            )

        if step.action == "assert_network_status":
            method = (step.http_method or "GET").upper()
            pat = step_path_pattern or step_path or "/"
            want_status = int(step.expected_status or 200)
            # Search responses recorded since the previous action first, bounded to approved scope.
            window = resp_entries[action_resp_cursor:]
            matches = [
                e
                for e in window
                if _matches_network_entry(
                    e,
                    method=method,
                    path_pattern=pat,
                    allowed_origins=allowed_origins,
                    allowed_paths=allowed_paths,
                )
            ]
            if not matches:
                return _finish(
                    "fail",
                    actual=f"No in-scope {method} response matching '{pat}' captured since last action.",
                    expected=f"{method} {pat} -> HTTP {want_status}",
                    error_category="assertion",
                    network_meta={
                        "method": method,
                        "path_pattern": pat,
                        "expected_status": want_status,
                        "observed_statuses": [],
                        "recent_count": len(window),
                    },
                )
            last_match = matches[-1]
            got_status = int(last_match.get("status_code") or 0)
            ok = got_status == want_status
            net_meta = {
                "method": method,
                "path_pattern": pat,
                "matched_route": last_match.get("route", ""),
                "expected_status": want_status,
                "actual_status": got_status,
                "timestamp_utc": last_match.get("timestamp_utc", ""),
                "match_count": len(matches),
            }
            return _finish(
                "pass" if ok else "fail",
                actual=f"{method} {last_match.get('route', pat)} returned HTTP {got_status}",
                expected=f"{method} {pat} -> HTTP {want_status}",
                error_category="" if ok else "assertion",
                network_meta=net_meta,
            )

        if step.action == "press" and step.locator is None:
            key = (step_value or "").strip()
            if key not in ALLOWED_PRESS_KEYS:
                return _finish(
                    "blocked",
                    actual=f"Disallowed key '{key}'.",
                    expected=f"One of {sorted(ALLOWED_PRESS_KEYS)}",
                    error_category="runner",
                )
            page.keyboard.press(key)
            page.wait_for_timeout(200)
            return _finish("pass", actual=f"Pressed key '{key}'", expected="Key press succeeds")

        assert step.locator is not None
        loc = _resolve_locator(page, step.locator)

        if step.action in {"click", "fill", "clear", "select", "check", "press", "wait_for"}:
            cnt = loc.count()
            if cnt == 0:
                return _finish(
                    "blocked",
                    actual=f"Locator matched 0 elements ({step.locator.by}:{step.locator.value}).",
                    expected="1 matching element",
                    error_category="locator",
                )
            if cnt > 1:
                return _finish(
                    "blocked",
                    actual=f"Ambiguous locator matched {cnt} elements ({step.locator.by}:{step.locator.value}).",
                    expected="1 unique matching element",
                    error_category="locator",
                )

            if step.action == "click":
                loc.click(timeout=timeout)
                page.wait_for_timeout(200)
            elif step.action == "fill":
                val = secrets.get(step.secret_ref, "") if step.secret_ref else (step_value or "")
                if step.secret_ref and step.secret_ref not in secrets:
                    return _finish(
                        "blocked",
                        actual=f"Missing secret reference '{step.secret_ref}'.",
                        expected="Resolved secret ref",
                        error_category="runner",
                    )
                loc.fill(val, timeout=timeout)
            elif step.action == "clear":
                loc.clear(timeout=timeout)
            elif step.action == "select":
                loc.select_option(step_value or "", timeout=timeout)
            elif step.action == "check":
                loc.check(timeout=timeout)
            elif step.action == "press":
                key = (step_value or "").strip()
                if key not in ALLOWED_PRESS_KEYS:
                    return _finish(
                        "blocked",
                        actual=f"Disallowed key '{key}'.",
                        expected=f"One of {sorted(ALLOWED_PRESS_KEYS)}",
                        error_category="runner",
                    )
                loc.press(key, timeout=timeout)
                page.wait_for_timeout(200)
            elif step.action == "wait_for":
                loc.wait_for(state="visible", timeout=timeout)

            actual_label = "[REDACTED_SECRET]" if step.secret_ref else (step_value or "ok")
            return _finish(
                "pass",
                actual=f"Executed {step.action} ({actual_label})",
                expected="Action succeeds",
            )

        if step.action == "extract_text":
            assert step.var_name is not None
            if is_sensitive_var_name(step.var_name):
                return _finish(
                    "blocked",
                    actual=f"Refused to extract into sensitive variable '{step.var_name}'.",
                    expected="Non-sensitive variable name",
                    error_category="runner",
                )
            if loc.count() == 0:
                return _finish(
                    "blocked",
                    actual=f"Locator matched 0 elements ({step.locator.by}:{step.locator.value}).",
                    expected="1 matching element to extract text from",
                    error_category="locator",
                )
            raw_txt = loc.first.inner_text(timeout=timeout).strip()
            extracted = raw_txt
            if step.regex:
                m = re.search(step.regex, raw_txt)
                if not m:
                    return _finish(
                        "fail",
                        actual=f"Text '{redact_text(raw_txt)[:160]}' did not match regex '{step.regex}'.",
                        expected=f"Match for regex '{step.regex}'",
                        error_category="assertion",
                    )
                extracted = m.group(1) if m.groups() else m.group(0)
            if _SECRET_VALUE_RE.search(extracted):
                return _finish(
                    "blocked",
                    actual="Refused to store extracted text that resembles a credential/token.",
                    expected="Non-sensitive text value",
                    error_category="runner",
                )
            vars_store[step.var_name] = extracted[:500]
            return _finish(
                "pass",
                actual=f"Extracted {{{{vars.{step.var_name}}}}} = '{redact_text(extracted)[:120]}'",
                expected=f"Capture variable '{step.var_name}'",
            )

        if step.action == "assert_visible":
            visible = loc.count() > 0 and loc.first.is_visible()
            return _finish(
                "pass" if visible else "fail",
                actual="visible" if visible else "not visible",
                expected="visible",
                error_category="" if visible else "assertion",
            )

        if step.action == "assert_not_visible":
            if page_load_error or (page.url or "").startswith("about:blank"):
                return _finish(
                    "blocked",
                    actual=f"Cannot run negative visibility assertion because page did not load cleanly ({page_load_error or page.url}).",
                    expected="Loaded page without element visible",
                    error_category="network",
                )
            with contextlib.suppress(Exception):
                page.wait_for_load_state("domcontentloaded", timeout=min(timeout, 5000))
            page.wait_for_timeout(150)
            visible = loc.count() > 0 and loc.first.is_visible()
            return _finish(
                "pass" if not visible else "fail",
                actual="not visible" if not visible else "visible",
                expected="not visible",
                error_category="" if not visible else "assertion",
            )

        if step.action == "assert_text":
            want = step_expected or ""
            actual_txt = loc.first.inner_text(timeout=timeout).strip() if loc.count() > 0 else ""
            ok = want in actual_txt
            return _finish(
                "pass" if ok else "fail",
                actual=actual_txt[:240] or "(element missing)",
                expected=want,
                error_category="" if ok else "assertion",
            )

        if step.action == "assert_not_text":
            if page_load_error or (page.url or "").startswith("about:blank"):
                return _finish(
                    "blocked",
                    actual=f"Cannot run negative text assertion because page did not load cleanly ({page_load_error or page.url}).",
                    expected=f"Loaded page without text '{step_expected or ''}'",
                    error_category="network",
                )
            with contextlib.suppress(Exception):
                page.wait_for_load_state("domcontentloaded", timeout=min(timeout, 5000))
            page.wait_for_timeout(150)
            want = step_expected or ""
            if loc.count() == 0:
                return _finish(
                    "blocked",
                    actual=f"Locator matched 0 elements ({step.locator.by}:{step.locator.value}); negative text check requires a present container element.",
                    expected=f"Present element not containing '{want}'",
                    error_category="locator",
                )
            actual_txt = loc.first.inner_text(timeout=timeout).strip()
            ok = want not in actual_txt
            return _finish(
                "pass" if ok else "fail",
                actual=actual_txt[:240] or "(empty)",
                expected=f"Must NOT contain: {want}",
                error_category="" if ok else "assertion",
            )

        if step.action == "assert_count":
            actual_cnt = int(loc.count())
            ok = actual_cnt == int(step.expected_count or 0)
            return _finish(
                "pass" if ok else "fail",
                actual=str(actual_cnt),
                expected=str(step.expected_count),
                error_category="" if ok else "assertion",
            )

        if step.action == "assert_value":
            want = step_expected or ""
            actual_val = loc.first.input_value(timeout=timeout) if loc.count() > 0 else ""
            ok = actual_val == want
            return _finish(
                "pass" if ok else "fail",
                actual=redact_text(actual_val)[:200],
                expected=want,
                error_category="" if ok else "assertion",
            )

        return _finish(
            "blocked",
            actual=f"Unsupported action '{step.action}'.",
            error_category="runner",
        )
    except PwTimeoutError:
        return _finish(
            "blocked",
            actual=f"Step timed out after {timeout} ms.",
            expected=step_expected or "",
            error_category="timeout",
        )
    except Exception as exc:
        err_msg = redact_text(str(exc))[:240]
        cat = "scope" if "ERR_BLOCKED_BY_CLIENT" in err_msg else "runner"
        return _finish(
            "blocked",
            actual=f"Runner error: {err_msg}",
            expected=step_expected or "",
            error_category=cat,
        )


def run_workflow_plan(
    plan: ActionPlan,
    *,
    base_origin: str,
    allowed_origins: list[str],
    allowed_paths: list[str] | None = None,
    step_timeout_ms: int = 30_000,
    run_timeout_s: float = 300.0,
    headless: bool = True,
    secrets: dict[str, str] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    mask_sensitive: bool = True,
    mask_selectors: list[str] | None = None,
    mask_color: str = DEFAULT_MASK_COLOR,
    storage_state: dict[str, Any] | None = None,
) -> WorkflowRunResult:
    """Execute an approved typed ActionPlan inside a fresh isolated Chromium context."""
    from playwright.sync_api import sync_playwright

    events: list[ConsoleOrNetworkEvent] = []
    step_results: list[StepExecutionResult] = []
    deadline = time.monotonic() + run_timeout_s
    final_url = ""
    final_title = ""
    secret_map = secrets or {}

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        wf_ctx_kwargs: dict[str, Any] = {
            "viewport": {"width": 1440, "height": 900},
            "accept_downloads": False,
            "service_workers": "block",
        }
        if storage_state is not None:
            wf_ctx_kwargs["storage_state"] = storage_state
        context = browser.new_context(**wf_ctx_kwargs)
        wf_policy_mode = (
            NetworkPolicyMode.AUTHORIZED_MUTATION
            if plan.allow_mutations
            else NetworkPolicyMode.APPROVED_EXECUTION
        )
        try:
            _install_scope_guard(
                context,
                allowed_origins=allowed_origins,
                allowed_paths=allowed_paths,
                events=events,
                policy_mode=wf_policy_mode,
            )
            page = context.new_page()
            page.on("popup", lambda popup: popup.close())
            _attach_listeners(page, events)

            response_log: list[dict[str, Any]] = []
            extracted_vars: dict[str, str] = {}
            page_state: dict[str, str] = {"load_error": ""}
            action_resp_cursor = 0

            def _on_wf_response(resp: Any) -> None:
                with contextlib.suppress(Exception):
                    req = resp.request
                    method = str(getattr(req, "method", "GET") or "GET").upper()
                    res_type = str(getattr(req, "resource_type", "") or "")
                    status_code = int(resp.status)
                    entry = {
                        "method": method,
                        "url": str(resp.url),
                        "route": sanitize_route(resp.url),
                        "status_code": status_code,
                        "resource_type": res_type,
                        "timestamp_utc": _utc_now_iso(),
                    }
                    if len(response_log) >= 200:
                        response_log.pop(0)
                    response_log.append(entry)
                    if res_type == "document":
                        if status_code >= 400:
                            page_state["load_error"] = f"HTTP {status_code} on {entry['route']}"
                        else:
                            page_state["load_error"] = ""

            page.on("response", _on_wf_response)

            for idx, step in enumerate(plan.steps, start=1):
                if cancel_check and cancel_check():
                    return WorkflowRunResult(
                        outcome="canceled",
                        summary=f"Canceled before step {idx}.",
                        step_results=step_results,
                        events=events,
                        final_url=sanitize_route(page.url),
                        final_title=page.title(),
                    )
                if time.monotonic() > deadline:
                    return WorkflowRunResult(
                        outcome="blocked",
                        summary=f"Run exceeded bounded timeout ({run_timeout_s:.0f}s) at step {idx}.",
                        step_results=step_results,
                        events=events,
                        final_url=sanitize_route(page.url),
                        final_title=page.title(),
                    )

                if step.action in {"navigate", "reload", "click", "press"}:
                    action_resp_cursor = len(response_log)
                    if step.action in {"navigate", "reload"}:
                        page_state["load_error"] = ""

                res = _execute_step(
                    page,
                    step,
                    base_origin=base_origin,
                    allowed_origins=allowed_origins,
                    allowed_paths=allowed_paths,
                    default_timeout_ms=step_timeout_ms,
                    secrets=secret_map,
                    extracted_vars=extracted_vars,
                    response_log=response_log,
                    action_resp_cursor=action_resp_cursor,
                    page_load_error=page_state["load_error"],
                )
                if step.action in {"navigate", "reload"} and res.status == "blocked":
                    page_state["load_error"] = res.actual
                res.step_index = idx
                if res.status in {"fail", "blocked"}:
                    try:
                        res.screenshot_bytes, _masked = capture_masked_screenshot(
                            page,
                            mask_enabled=mask_sensitive,
                            selectors=mask_selectors,
                            full_page=False,
                            timeout_ms=10_000,
                            mask_color=mask_color,
                        )
                    except Exception:
                        res.screenshot_bytes = None
                step_results.append(res)

                if res.status in {"fail", "blocked"}:
                    final_url = sanitize_route(page.url)
                    final_title = page.title()
                    summary = f"Step {idx} ({step.action}) {res.status.upper()}: {res.actual}"
                    return WorkflowRunResult(
                        outcome=res.status,
                        summary=summary,
                        step_results=step_results,
                        events=events,
                        final_url=final_url,
                        final_title=final_title,
                    )

            final_url = sanitize_route(page.url)
            final_title = page.title()
            return WorkflowRunResult(
                outcome="pass",
                summary=f"All {len(step_results)} step(s) passed.",
                step_results=step_results,
                events=events,
                final_url=final_url,
                final_title=final_title,
            )
        finally:
            context.close()
            browser.close()


# Simple process-wide lock ensuring at most one active browser session (NFR-03 / Section 11).
_BROWSER_LOCK = threading.Lock()


def acquire_browser_slot() -> bool:
    return _BROWSER_LOCK.acquire(blocking=False)


def release_browser_slot() -> None:
    if _BROWSER_LOCK.locked():
        _BROWSER_LOCK.release()
