"""Isolated Playwright Chromium browser runner (SRS v2.0 P2-01..P2-09).

Enforces:
- Dedicated ephemeral browser context (no personal cookies/profiles)
- Route interception denying origins/paths outside approved scope
- No popups, downloads, or service workers
- Sanitized console/page/network error capture (no raw headers/bodies/secrets)
- Bounded step/run timeouts, explicit cancel checks, and guaranteed cleanup
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from app.policy.network_policy import (
    READONLY_INIT_SCRIPT,
    NetworkPolicyMode,
    evaluate_browser_request,
    is_readonly_mode,
)
from app.policy.redaction import redact_text
from app.runners.browser_inspect import READ_ONLY_INSPECT_SCRIPT, summarize_inventory
from app.runners.contracts import (
    ActionPlan,
    ConsoleOrNetworkEvent,
    LocatorSpec,
    StepExecutionResult,
    WebActionStep,
    WorkflowRunResult,
)
from app.runners.policy_adapter import is_url_in_scope, sanitize_route
from app.runners.screenshot_privacy import DEFAULT_MASK_COLOR, capture_masked_screenshot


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
) -> StepExecutionResult:
    from playwright.sync_api import TimeoutError as PwTimeoutError

    timeout = step.timeout_ms or default_timeout_ms
    t0 = time.monotonic()

    try:
        if step.action == "navigate":
            target = f"{base_origin.rstrip('/')}{step.path}"
            if not is_url_in_scope(
                target, allowed_origins=allowed_origins, allowed_paths=allowed_paths
            ):
                return StepExecutionResult(
                    step_index=0,
                    action=step.action,
                    status="blocked",
                    actual="Navigation blocked by environment scope policy.",
                    expected=step.path or "",
                    error_category="scope",
                    duration_ms=int((time.monotonic() - t0) * 1000),
                )
            page.goto(target, wait_until="load", timeout=timeout)
            page.wait_for_timeout(200)
            if not is_url_in_scope(
                page.url, allowed_origins=allowed_origins, allowed_paths=allowed_paths
            ):
                return StepExecutionResult(
                    step_index=0,
                    action=step.action,
                    status="blocked",
                    actual="Redirected outside approved scope; aborted.",
                    expected=step.path or "",
                    error_category="scope",
                    duration_ms=int((time.monotonic() - t0) * 1000),
                )
            return StepExecutionResult(
                step_index=0,
                action=step.action,
                status="pass",
                actual=sanitize_route(page.url),
                expected=step.path or "",
                duration_ms=int((time.monotonic() - t0) * 1000),
            )

        if step.action == "assert_url":
            want = step.expected or step.path or ""
            actual_url = sanitize_route(page.url)
            ok = want in actual_url
            return StepExecutionResult(
                step_index=0,
                action=step.action,
                status="pass" if ok else "fail",
                actual=actual_url,
                expected=want,
                error_category="" if ok else "assertion",
                duration_ms=int((time.monotonic() - t0) * 1000),
            )

        assert step.locator is not None
        loc = _resolve_locator(page, step.locator)

        if step.action in {"click", "fill", "select", "check", "wait_for"}:
            cnt = loc.count()
            if cnt == 0:
                return StepExecutionResult(
                    step_index=0,
                    action=step.action,
                    status="blocked",
                    actual=f"Locator matched 0 elements ({step.locator.by}:{step.locator.value}).",
                    expected="1 matching element",
                    error_category="locator",
                    duration_ms=int((time.monotonic() - t0) * 1000),
                )
            if cnt > 1:
                return StepExecutionResult(
                    step_index=0,
                    action=step.action,
                    status="blocked",
                    actual=f"Ambiguous locator matched {cnt} elements ({step.locator.by}:{step.locator.value}).",
                    expected="1 unique matching element",
                    error_category="locator",
                    duration_ms=int((time.monotonic() - t0) * 1000),
                )

            if step.action == "click":
                loc.click(timeout=timeout)
                page.wait_for_timeout(200)
            elif step.action == "fill":
                val = secrets.get(step.secret_ref, "") if step.secret_ref else (step.value or "")
                if step.secret_ref and step.secret_ref not in secrets:
                    return StepExecutionResult(
                        step_index=0,
                        action=step.action,
                        status="blocked",
                        actual=f"Missing secret reference '{step.secret_ref}'.",
                        expected="Resolved secret ref",
                        error_category="runner",
                        duration_ms=int((time.monotonic() - t0) * 1000),
                    )
                loc.fill(val, timeout=timeout)
            elif step.action == "select":
                loc.select_option(step.value or "", timeout=timeout)
            elif step.action == "check":
                loc.check(timeout=timeout)
            elif step.action == "wait_for":
                loc.wait_for(state="visible", timeout=timeout)

            actual_label = "[REDACTED_SECRET]" if step.secret_ref else (step.value or "ok")
            return StepExecutionResult(
                step_index=0,
                action=step.action,
                status="pass",
                actual=f"Executed {step.action} ({actual_label})",
                expected="Action succeeds",
                duration_ms=int((time.monotonic() - t0) * 1000),
            )

        if step.action == "assert_visible":
            visible = loc.count() > 0 and loc.first.is_visible()
            return StepExecutionResult(
                step_index=0,
                action=step.action,
                status="pass" if visible else "fail",
                actual="visible" if visible else "not visible",
                expected="visible",
                error_category="" if visible else "assertion",
                duration_ms=int((time.monotonic() - t0) * 1000),
            )

        if step.action == "assert_text":
            want = step.expected or ""
            actual_txt = loc.first.inner_text(timeout=timeout).strip() if loc.count() > 0 else ""
            ok = want in actual_txt
            return StepExecutionResult(
                step_index=0,
                action=step.action,
                status="pass" if ok else "fail",
                actual=actual_txt[:240] or "(element missing)",
                expected=want,
                error_category="" if ok else "assertion",
                duration_ms=int((time.monotonic() - t0) * 1000),
            )

        if step.action == "assert_count":
            actual_cnt = int(loc.count())
            ok = actual_cnt == int(step.expected_count or 0)
            return StepExecutionResult(
                step_index=0,
                action=step.action,
                status="pass" if ok else "fail",
                actual=str(actual_cnt),
                expected=str(step.expected_count),
                error_category="" if ok else "assertion",
                duration_ms=int((time.monotonic() - t0) * 1000),
            )

        if step.action == "assert_value":
            want = step.expected or ""
            actual_val = loc.first.input_value(timeout=timeout) if loc.count() > 0 else ""
            ok = actual_val == want
            return StepExecutionResult(
                step_index=0,
                action=step.action,
                status="pass" if ok else "fail",
                actual=redact_text(actual_val)[:200],
                expected=want,
                error_category="" if ok else "assertion",
                duration_ms=int((time.monotonic() - t0) * 1000),
            )

        return StepExecutionResult(
            step_index=0,
            action=step.action,
            status="blocked",
            actual=f"Unsupported action '{step.action}'.",
            error_category="runner",
            duration_ms=int((time.monotonic() - t0) * 1000),
        )
    except PwTimeoutError:
        return StepExecutionResult(
            step_index=0,
            action=step.action,
            status="blocked",
            actual=f"Step timed out after {timeout} ms.",
            expected=step.expected or "",
            error_category="timeout",
            duration_ms=int((time.monotonic() - t0) * 1000),
        )
    except Exception as exc:
        err_msg = redact_text(str(exc))[:240]
        cat = "scope" if "ERR_BLOCKED_BY_CLIENT" in err_msg else "runner"
        return StepExecutionResult(
            step_index=0,
            action=step.action,
            status="blocked",
            actual=f"Runner error: {err_msg}",
            expected=step.expected or "",
            error_category=cat,
            duration_ms=int((time.monotonic() - t0) * 1000),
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

                res = _execute_step(
                    page,
                    step,
                    base_origin=base_origin,
                    allowed_origins=allowed_origins,
                    allowed_paths=allowed_paths,
                    default_timeout_ms=step_timeout_ms,
                    secrets=secret_map,
                )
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
