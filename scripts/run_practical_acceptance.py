"""Practical Acceptance & Hardening Benchmark Runner (34 labeled defects + 12 clean controls).

Runs TestPilot AI's REAL Playwright Chromium, Pillow visual diff, non-submitting field matrix,
HTTPX API Lab, Finding->Bug conversion, and security policy checks against an isolated localhost
synthetic QA application. Saves screenshots, JSON metrics, and verbatim results.

Zero external network traffic, zero company data, AI_PROVIDER=disabled.
"""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import socket
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from alembic import command
from alembic.config import Config
from app.config import Settings
from app.db.session import get_engine, init_db
from app.main import create_app
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.testclient import TestClient

OUT_DIR = Path("docs/phase_acceptance/practical_acceptance_artifacts")
OUT_JSON = Path("eval/practical_acceptance_benchmark_results.json")
OUT_DATASET = Path("eval/practical_acceptance_benchmark.json")


class _MEMSTAT(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def _sys_mem() -> dict[str, Any]:
    m = _MEMSTAT()
    m.dwLength = ctypes.sizeof(m)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return {
        "total_gb": round(m.ullTotalPhys / 1024**3, 2),
        "avail_gb": round(m.ullAvailPhys / 1024**3, 2),
        "load_pct": int(m.dwMemoryLoad),
        "cpu_count": os.cpu_count() or 1,
    }


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _build_benchmark_app() -> FastAPI:
    app = FastAPI(title="TestPilot Practical Benchmark AUT", version="1.0.0")

    def _html(title: str, body: str) -> HTMLResponse:
        return HTMLResponse(
            f"""<!doctype html><html lang="en"><head><meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{title}</title>
<style>
  body {{ font-family: system-ui, sans-serif; margin: 16px; line-height: 1.5; }}
  .card {{ border: 1px solid #cbd5e1; padding: 12px; border-radius: 6px; }}
  label {{ display: block; margin-top: 8px; font-weight: 600; }}
</style></head><body>{body}</body></html>"""
        )

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    # Workflow pages
    @app.get("/orders", response_class=HTMLResponse)
    def orders() -> HTMLResponse:
        return _html("Orders", '<h1>Orders</h1><a href="/orders/sample">Sample order</a>')

    @app.get("/orders/sample", response_class=HTMLResponse)
    def order_ok() -> HTMLResponse:
        return _html(
            "Order details",
            '<h1>Order details</h1><p data-testid="order-total">149.50</p><button>Save</button>',
        )

    @app.get("/orders/flawed", response_class=HTMLResponse)
    def order_flawed() -> HTMLResponse:
        return _html("Error", "<h1>Unexpected Error Page</h1><p>Something broke.</p>")

    @app.get("/orders/redirect-err")
    def order_redir_err() -> RedirectResponse:
        return RedirectResponse(url="/orders/flawed", status_code=302)

    @app.get("/orders/redirect-outside")
    def order_redir_outside() -> RedirectResponse:
        return RedirectResponse(url="https://example.invalid/blocked-test", status_code=302)

    # Text + UI + Layout showcase (10 seeded text defects + 4 clean Unicode/currency/TM + 5 layout defects)
    @app.get("/showcase/flawed", response_class=HTMLResponse)
    def showcase_flawed() -> HTMLResponse:
        return _html(
            "Benchmark Flawed UI",
            """
            <h1>Order Details@@</h1>
            <p>வணக்கம் வாடிக்கையாளர்</p>
            <p>Price ₹100.00</p>
            <p>SampleShop™ — All rights reserved</p>
            <p>Order ID: ORD-1001</p>
            <p>Pending\uFFFD status</p>
            <p style="white-space:pre;">Order  Summary</p>
            <p>Confirm the the order</p>
            <p>Please signin to continue</p>
            <span>Discount??</span>
            <span>Total__Amount</span>
            <button type="button">Submit!!</button>
            <button type="button">Save@</button>
            <button type="button">Checkout#</button>
            <div style="width:560px;border:1px solid #999;padding:6px;">Overflow box for 390px viewport</div>
            <div style="width:80px;overflow:hidden;white-space:nowrap;">Very long clipped heading label</div>
            <img src="/missing-banner.png" alt="Broken banner" />
            <input type="text" name="coupon_code" placeholder="" />
            <button type="button" style="position:relative;left:430px;">Offscreen Next</button>
            """,
        )

    @app.get("/showcase/clean", response_class=HTMLResponse)
    def showcase_clean() -> HTMLResponse:
        return _html(
            "Benchmark Clean UI",
            """
            <h1>Order Details</h1>
            <div class="card">
              <p>வணக்கம் வாடிக்கையாளர்</p>
              <p>Price ₹100.00</p>
              <p>SampleShop™ — All rights reserved</p>
              <label for="clean_code">Promo code</label>
              <input id="clean_code" name="clean_code" type="text" maxlength="20" />
              <button type="button">Save</button>
            </div>
            """,
        )

    @app.get("/showcase/visual-shifted", response_class=HTMLResponse)
    def showcase_shifted() -> HTMLResponse:
        return _html(
            "Benchmark Clean UI",
            """
            <h1 style="color:#dc2626;margin-left:32px;">Order Details</h1>
            <div class="card" style="background:#fee2e2;">
              <p>வணக்கம் வாடிக்கையாளர்</p>
              <p>Price ₹100.00</p>
              <p>SampleShop™ — All rights reserved</p>
              <label for="clean_code">Promo code</label>
              <input id="clean_code" name="clean_code" type="text" maxlength="20" />
              <button type="button">Save</button>
            </div>
            """,
        )

    # Input validation form (6 flawed fields + 2 clean fields)
    @app.get("/form/benchmark", response_class=HTMLResponse)
    def form_bench() -> HTMLResponse:
        return _html(
            "Form Benchmark",
            """
            <h1>Create order</h1>
            <form class="card">
              <label for="missing_req">Customer Name (missing required)</label>
              <input id="missing_req" name="missing_req" type="text" />

              <label for="bad_max">Qty Max Missing</label>
              <input id="bad_max" name="bad_max" type="number" min="1" value="1" />

              <label for="bad_min">Qty Min Missing</label>
              <input id="bad_min" name="bad_min" type="number" max="99" value="1" />

              <label for="plain_email">Email as plain text</label>
              <input id="plain_email" name="plain_email" type="text" required />

              <label for="no_maxlen">Short Code missing maxlength</label>
              <input id="no_maxlen" name="no_maxlen" type="text" />

              <label for="minlen_broken">Tag missing minlength</label>
              <input id="minlen_broken" name="minlen_broken" type="text" />

              <label for="good_name">Good Name</label>
              <input id="good_name" name="good_name" type="text" required maxlength="20" />

              <label for="good_qty">Good Quantity</label>
              <input id="good_qty" name="good_qty" type="number" min="1" max="99" value="1" />

              <button type="submit">Save</button>
            </form>
            """,
        )

    # API benchmark endpoints (8 defects + 2 clean)
    @app.get("/api/orders/healthy")
    def api_healthy() -> JSONResponse:
        return JSONResponse(
            {"id": "ORD-1001", "total": 149.5, "active": True, "items": ["a", "b"]},
            status_code=200,
            headers={"X-Request-Trace": "trace-ok-1"},
        )

    @app.get("/api/auth-check")
    def api_auth(request: Request) -> JSONResponse:
        auth = request.headers.get("authorization", "")
        if not auth.startswith("Bearer ") or len(auth) < 12:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return JSONResponse({"ok": True, "auth_present": True}, status_code=200)

    @app.get("/api/orders/missing-id")
    def api_missing_id() -> JSONResponse:
        return JSONResponse({"total": 100}, status_code=200)

    @app.get("/api/orders/wrong-type")
    def api_wrong_type() -> JSONResponse:
        return JSONResponse({"id": "ORD-2", "total": "149.50"}, status_code=200)

    @app.get("/api/orders/server-error")
    def api_500() -> JSONResponse:
        return JSONResponse({"error": "boom"}, status_code=500)

    @app.get("/api/orders/bad-json")
    def api_bad_json() -> Response:
        return Response(content="{broken-json", media_type="application/json", status_code=200)

    @app.get("/api/orders/slow")
    def api_slow() -> JSONResponse:
        time.sleep(0.12)
        return JSONResponse({"id": "ORD-SLOW"}, status_code=200)

    @app.get("/api/orders/missing-header")
    def api_missing_hdr() -> JSONResponse:
        return JSONResponse({"id": "ORD-3"}, status_code=200)

    @app.get("/api/orders/wrong-count")
    def api_wrong_count() -> JSONResponse:
        return JSONResponse({"items": ["only-one"]}, status_code=200)

    @app.get("/api/orders/bool-trap")
    def api_bool_trap() -> JSONResponse:
        return JSONResponse({"active": True}, status_code=200)

    return app


def _score(items: list[dict[str, Any]]) -> dict[str, Any]:
    tp = sum(1 for x in items if x["expected_defect"] and x["detected"])
    fn = sum(1 for x in items if x["expected_defect"] and not x["detected"])
    fp = sum(1 for x in items if not x["expected_defect"] and x["detected"])
    tn = sum(1 for x in items if not x["expected_defect"] and not x["detected"])
    prec = round(tp / (tp + fp) * 100, 1) if (tp + fp) else None
    rec = round(tp / (tp + fn) * 100, 1) if (tp + fn) else None
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "precision_pct": prec, "recall_pct": rec}


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DATASET.parent.mkdir(parents=True, exist_ok=True)

    port = _free_port()
    aut = _build_benchmark_app()
    server = uvicorn.Server(uvicorn.Config(aut, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}"
    for _ in range(40):
        try:
            if httpx.get(f"{base_url}/healthz", timeout=1, trust_env=False).status_code == 200:
                break
        except Exception:
            time.sleep(0.1)

    tmp_dir = Path(tempfile.mkdtemp(prefix="testpilot_practical_"))
    db_path = tmp_dir / "testpilot.db"
    settings = Settings(
        data_dir=tmp_dir,
        db_url=f"sqlite:///{db_path.as_posix()}",
        ai_provider="disabled",
        enable_browser=True,
        enable_ui_checks=True,
        enable_api_lab=True,
        enable_reporting=True,
        enable_agent=True,
        app_token="practical-bench-token-987654",  # noqa: S106 - ephemeral local benchmark token
    )
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.resolved_db_url)
    command.upgrade(cfg, "head")
    init_db(settings)
    headers = {"Authorization": f"Bearer {settings.get_or_create_token()}"}

    mem_start = _sys_mem()
    cpu_t0 = time.process_time()
    wall_t0 = time.monotonic()
    results: list[dict[str, Any]] = []
    security_checks: dict[str, Any] = {}
    screenshots: list[str] = []

    def _rec(item_id: str, cat: str, expected_defect: bool, detected: bool, note: str, needs_human: str = "none") -> None:
        results.append(
            {
                "id": item_id,
                "category": cat,
                "expected_defect": expected_defect,
                "detected": detected,
                "note": note,
                "human_action": needs_human,
            }
        )

    try:
        with TestClient(create_app(settings)) as client:
            proj = client.post(
                "/api/v1/projects",
                headers=headers,
                json={"name": "Practical Acceptance", "key": "PRAC", "scope_acknowledged": True},
            ).json()["data"]
            pid = proj["id"]
            other = client.post(
                "/api/v1/projects",
                headers=headers,
                json={"name": "Isolation Check", "key": "ISOL", "scope_acknowledged": True},
            ).json()["data"]
            other_pid = other["id"]
            env = client.post(
                f"/api/v1/projects/{pid}/environments",
                headers=headers,
                json={
                    "name": "Local Benchmark AUT",
                    "kind": "local",
                    "base_url": base_url,
                    "allow_mutations": False,
                    "authorization_note": "Controlled local benchmark only",
                },
            ).json()["data"]

            # 1) WORKFLOWS (4 defects + 2 clean controls)
            def _run_wf(name: str, steps: list[dict[str, Any]]) -> dict[str, Any]:
                wf = client.post(
                    f"/api/v1/projects/{pid}/workflows",
                    headers=headers,
                    json={"title": name, "plan": {"schema_version": 1, "adapter": "web", "name": name, "steps": steps}},
                ).json()["data"]
                app_r = client.post(
                    f"/api/v1/projects/{pid}/workflows/{wf['id']}/approve",
                    headers=headers,
                    json={"environment_id": env["id"]},
                ).json()["data"]
                return client.post(
                    f"/api/v1/projects/{pid}/workflows/{wf['id']}/run",
                    headers=headers,
                    json={"approval_id": app_r["approval_id"], "headless": True},
                ).json()["data"]

            w1 = _run_wf("WF-01 wrong heading", [{"action": "navigate", "path": "/orders/flawed"}, {"action": "assert_visible", "locator": {"by": "role", "role": "heading", "value": "Order details"}}])
            _rec("WF-01", "workflow", True, w1["outcome"] == "fail", f"outcome={w1['outcome']}", "confirm_bug")
            w2 = _run_wf("WF-02 missing locator", [{"action": "navigate", "path": "/orders/sample"}, {"action": "click", "locator": {"by": "role", "role": "button", "value": "Save Changes"}}])
            _rec("WF-02", "workflow", True, w2["outcome"] in {"blocked", "fail"}, f"outcome={w2['outcome']} (classified locator blocker)", "triage_locator")
            w3 = _run_wf("WF-03 wrong redirect path", [{"action": "navigate", "path": "/orders/redirect-err"}, {"action": "assert_url", "expected": "/orders/sample"}])
            _rec("WF-03", "workflow", True, w3["outcome"] == "fail", f"outcome={w3['outcome']}", "confirm_bug")
            w4 = _run_wf("WF-04 missing order-total", [{"action": "navigate", "path": "/orders/flawed"}, {"action": "assert_visible", "locator": {"by": "test_id", "value": "order-total"}}])
            _rec("WF-04", "workflow", True, w4["outcome"] == "fail", f"outcome={w4['outcome']}", "confirm_bug")
            wc1 = _run_wf("WF-CLEAN-1 healthy order flow", [{"action": "navigate", "path": "/orders"}, {"action": "click", "locator": {"by": "role", "role": "link", "value": "Sample order"}}, {"action": "assert_visible", "locator": {"by": "role", "role": "heading", "value": "Order details"}}])
            _rec("WF-CLEAN-1", "workflow", False, wc1["outcome"] != "pass", f"outcome={wc1['outcome']}")
            wc2 = _run_wf("WF-CLEAN-2 form loads", [{"action": "navigate", "path": "/form/benchmark"}, {"action": "assert_visible", "locator": {"by": "role", "role": "button", "value": "Save"}}])
            _rec("WF-CLEAN-2", "workflow", False, wc2["outcome"] != "pass", f"outcome={wc2['outcome']}")

            # Verify invalid workflow schema now cleanly returns HTTP 422 (regression check for defect #1!)
            bad_wf = client.post(
                f"/api/v1/projects/{pid}/workflows",
                headers=headers,
                json={"title": "Bad Locator", "plan": {"schema_version": 1, "adapter": "web", "name": "Bad", "steps": [{"action": "assert_visible", "locator": {"by": "role", "role": "heading"}}]}},
            )
            security_checks["invalid_workflow_returns_422_not_500"] = bad_wf.status_code == 422

            # 2) TEXT + UI/LAYOUT + VISUAL (10 text + 6 UI + 6 clean controls)
            t_scan = time.monotonic()
            scan = client.post(
                f"/api/v1/projects/{pid}/inspections/scan",
                headers=headers,
                json={
                    "environment_id": env["id"],
                    "url": f"{base_url}/showcase/flawed",
                    "viewports": [[1440, 900], [390, 844]],
                    "preferred_terms": {"signin": "Sign in"},
                },
            ).json()["data"]
            scan_ms = int((time.monotonic() - t_scan) * 1000)
            by_vp = {s["viewport"]: s for s in scan["scans"]}
            text_1440 = by_vp["1440x900"]["text_findings"]
            layout_1440 = by_vp["1440x900"]["layout_findings"]
            layout_390 = by_vp["390x844"]["layout_findings"]

            # Save real screenshots!
            for label, key in [
                ("flawed_1440x900.png", by_vp["1440x900"]["screenshot_key"]),
                ("flawed_390x844.png", by_vp["390x844"]["screenshot_key"]),
            ]:
                blob = client.get(f"/api/v1/projects/{pid}/evidence/{key}", headers=headers).content
                (OUT_DIR / label).write_bytes(blob)
                screenshots.append(label)

            def _has_text(needle: str, rule_id: str | None = None) -> bool:
                return any(
                    needle.lower() in (f["excerpt"] + " " + f["title"]).lower()
                    and (rule_id is None or f["rule_id"] == rule_id)
                    for f in text_1440
                )

            _rec("TXT-01", "text", True, _has_text("Order Details@@", "text.repeated_punctuation"), "Order Details@@", "clarify_expected")
            _rec("TXT-02", "text", True, _has_text("Submit!!", "text.repeated_punctuation"), "Submit!!", "clarify_expected")
            _rec("TXT-03", "text", True, _has_text("Save@", "text.stray_symbol"), "Save@", "clarify_expected")
            _rec("TXT-04", "text", True, _has_text("\uFFFD", "text.replacement_char"), "Pending\\uFFFD status", "confirm_bug")
            _rec("TXT-05", "text", True, _has_text("Order  Summary", "text.repeated_whitespace"), "Order  Summary", "clarify_expected")
            _rec("TXT-06", "text", True, _has_text("the the", "text.duplicate_word"), "Confirm the the order", "confirm_bug")
            _rec("TXT-07", "text", True, _has_text("signin", "text.terminology_preference"), "Please signin to continue", "clarify_expected")
            _rec("TXT-08", "text", True, _has_text("Discount??", "text.repeated_punctuation"), "Discount??", "clarify_expected")
            _rec("TXT-09", "text", True, _has_text("Total__Amount", "text.repeated_punctuation"), "Total__Amount", "clarify_expected")
            _rec("TXT-10", "text", True, _has_text("Checkout#", "text.stray_symbol"), "Checkout#", "clarify_expected")
            _rec("TXT-CLEAN-1", "text", False, _has_text("வணக்கம்"), "Tamil Unicode preserved")
            _rec("TXT-CLEAN-2", "text", False, _has_text("₹100"), "Currency preserved")
            _rec("TXT-CLEAN-3", "text", False, _has_text("SampleShop™"), "Trademark preserved")
            _rec("TXT-CLEAN-4", "text", False, _has_text("ORD-1001"), "Normal ID preserved")

            l390_ids = {f["rule_id"] for f in layout_390}
            l1440_ids = {f["rule_id"] for f in layout_1440}
            _rec("UI-01", "ui_layout", True, "layout.horizontal_overflow" in l390_ids and "layout.horizontal_overflow" not in l1440_ids, "overflow only at 390x844", "confirm_bug")
            _rec("UI-02", "ui_layout", True, "layout.broken_image" in l1440_ids, "broken /missing-banner.png", "confirm_bug")
            _rec("UI-03", "ui_layout", True, "layout.clipped_content" in l1440_ids, "clipped 80px heading", "clarify_expected")
            _rec("UI-04", "ui_layout", True, "a11y.missing_label" in l1440_ids, "unlabeled coupon_code", "confirm_bug")
            _rec("UI-05", "ui_layout", True, "layout.control_off_viewport" in l390_ids, "off-viewport button at 390px", "confirm_bug")

            # Clean + visual diff
            clean_scan = client.post(
                f"/api/v1/projects/{pid}/inspections/scan",
                headers=headers,
                json={"environment_id": env["id"], "url": f"{base_url}/showcase/clean", "viewports": [[1440, 900]]},
            ).json()["data"]["scans"][0]
            shift_scan = client.post(
                f"/api/v1/projects/{pid}/inspections/scan",
                headers=headers,
                json={"environment_id": env["id"], "url": f"{base_url}/showcase/visual-shifted", "viewports": [[1440, 900]]},
            ).json()["data"]["scans"][0]

            for label, key in [("clean_1440x900.png", clean_scan["screenshot_key"])]:
                (OUT_DIR / label).write_bytes(client.get(f"/api/v1/projects/{pid}/evidence/{key}", headers=headers).content)
                screenshots.append(label)

            bl = client.post(
                f"/api/v1/projects/{pid}/visual/baselines",
                headers=headers,
                json={"observation_id": clean_scan["observation_id"], "build_label": "clean-v1", "tolerance_percent": 0.5},
            ).json()["data"]
            diff_ok = client.post(
                f"/api/v1/projects/{pid}/visual/diffs",
                headers=headers,
                json={"baseline_id": bl["id"], "current_observation_id": clean_scan["observation_id"]},
            ).json()["data"]
            diff_shift = client.post(
                f"/api/v1/projects/{pid}/visual/diffs",
                headers=headers,
                json={"baseline_id": bl["id"], "current_observation_id": shift_scan["observation_id"]},
            ).json()["data"]
            if diff_shift.get("diff_screenshot_key"):
                (OUT_DIR / "visual_diff_highlight.png").write_bytes(
                    client.get(f"/api/v1/projects/{pid}/evidence/{diff_shift['diff_screenshot_key']}", headers=headers).content
                )
                screenshots.append("visual_diff_highlight.png")

            _rec("UI-06", "ui_layout", True, diff_shift["status"] == "diff_detected", f"diff={diff_shift['diff_percent']}%", "review_visual_diff")
            _rec("UI-CLEAN-1", "ui_layout", False, len(clean_scan["layout_findings"]) > 0, f"clean layout findings={len(clean_scan['layout_findings'])}")
            _rec("UI-CLEAN-2", "ui_layout", False, diff_ok["status"] != "match", f"identical diff={diff_ok['diff_percent']}%")

            # 3) INPUT VALIDATION MATRIX (6 defects + 2 clean)
            def _run_field(sel: str, name: str, **kw: Any) -> dict[str, Any]:
                return client.post(
                    f"/api/v1/projects/{pid}/fields/run",
                    headers=headers,
                    json={
                        "environment_id": env["id"],
                        "url": f"{base_url}/form/benchmark",
                        "field_selector": sel,
                        "field_name": name,
                        "allow_submit": False,
                        **kw,
                    },
                ).json()["data"]

            f1 = _run_field("#missing_req", "missing_req", input_type="text", required=True)
            _rec("INP-01", "input_validation", True, f1["counts"]["fail"] > 0, f"counts={f1['counts']}", "confirm_bug")
            f2 = _run_field("#bad_max", "bad_max", input_type="number", min_num=1, max_num=99)
            _rec("INP-02", "input_validation", True, f2["counts"]["fail"] > 0, f"counts={f2['counts']}", "confirm_bug")
            f3 = _run_field("#bad_min", "bad_min", input_type="number", min_num=1, max_num=99)
            _rec("INP-03", "input_validation", True, f3["counts"]["fail"] > 0, f"counts={f3['counts']}", "confirm_bug")
            f4 = _run_field("#plain_email", "plain_email", input_type="email", required=True)
            _rec("INP-04", "input_validation", True, f4["counts"]["fail"] > 0, f"counts={f4['counts']}", "confirm_bug")
            f5 = _run_field("#no_maxlen", "no_maxlen", input_type="text", max_length=10)
            _rec("INP-05", "input_validation", True, f5["counts"]["fail"] > 0, f"counts={f5['counts']}", "confirm_bug")
            f6 = _run_field("#minlen_broken", "minlen_broken", input_type="text", min_length=4)
            _rec("INP-06", "input_validation", True, f6["counts"]["fail"] > 0, f"counts={f6['counts']}", "confirm_bug")
            fc1 = _run_field("#good_name", "good_name", input_type="text", required=True, max_length=20)
            _rec("INP-CLEAN-1", "input_validation", False, fc1["counts"]["fail"] > 0, f"counts={fc1['counts']}")
            fc2 = _run_field("#good_qty", "good_qty", input_type="number", min_num=1, max_num=99)
            _rec("INP-CLEAN-2", "input_validation", False, fc2["counts"]["fail"] > 0, f"counts={fc2['counts']}")

            # 4) API VALIDATION (8 defects + 2 clean)
            def _run_api(name: str, path: str, assertions: list[dict[str, Any]], secret_refs: list[str] | None = None, secrets: dict[str, str] | None = None) -> dict[str, Any]:
                r = client.post(
                    f"/api/v1/projects/{pid}/api-requests",
                    headers=headers,
                    json={"name": name, "method": "GET", "path": path, "secret_refs": secret_refs or [], "assertions": assertions},
                ).json()["data"]
                a = client.post(
                    f"/api/v1/projects/{pid}/api-requests/{r['id']}/approve",
                    headers=headers,
                    json={"environment_id": env["id"]},
                ).json()["data"]
                return client.post(
                    f"/api/v1/projects/{pid}/api-requests/{r['id']}/run",
                    headers=headers,
                    json={"approval_id": a["approval_id"], "secrets": secrets or {}},
                ).json()["data"], r["id"], a["approval_id"]

            a1, _, _ = _run_api("API-01 missing id", "/api/orders/missing-id", [{"operator": "json_exists", "path": "id"}])
            _rec("API-01", "api", True, a1["outcome"] == "fail", f"outcome={a1['outcome']}", "confirm_bug")
            a2, _, _ = _run_api("API-02 wrong type", "/api/orders/wrong-type", [{"operator": "json_type", "path": "total", "expected": "number"}])
            _rec("API-02", "api", True, a2["outcome"] == "fail", f"outcome={a2['outcome']}", "confirm_bug")
            a3, _, _ = _run_api("API-03 500 error", "/api/orders/server-error", [{"operator": "status_eq", "expected": 200}])
            _rec("API-03", "api", True, a3["outcome"] == "fail", f"outcome={a3['outcome']}", "confirm_bug")
            a4, _, _ = _run_api("API-04 bad json", "/api/orders/bad-json", [{"operator": "json_valid"}])
            _rec("API-04", "api", True, a4["outcome"] == "fail", f"outcome={a4['outcome']}", "confirm_bug")
            a5, _, _ = _run_api("API-05 slow latency", "/api/orders/slow", [{"operator": "duration_lt_ms", "expected": 30}])
            _rec("API-05", "api", True, a5["outcome"] == "fail", f"elapsed_ms={a5['elapsed_ms']}", "review_latency")
            a6, _, _ = _run_api("API-06 missing header", "/api/orders/missing-header", [{"operator": "header_exists", "path": "X-Request-Trace"}])
            _rec("API-06", "api", True, a6["outcome"] == "fail", f"outcome={a6['outcome']}", "confirm_bug")
            a7, _, _ = _run_api("API-07 wrong count", "/api/orders/wrong-count", [{"operator": "json_count_eq", "path": "items", "expected": 2}])
            _rec("API-07", "api", True, a7["outcome"] == "fail", f"outcome={a7['outcome']}", "confirm_bug")
            a8, _, _ = _run_api("API-08 bool trap", "/api/orders/bool-trap", [{"operator": "json_eq", "path": "active", "expected": 1}])
            _rec("API-08", "api", True, a8["outcome"] == "fail", f"outcome={a8['outcome']}", "confirm_bug")
            ac1, ac1_req, ac1_app = _run_api("API-CLEAN-1 healthy", "/api/orders/healthy", [{"operator": "status_eq", "expected": 200}, {"operator": "json_exists", "path": "id"}, {"operator": "json_type", "path": "total", "expected": "number"}, {"operator": "header_exists", "path": "X-Request-Trace"}, {"operator": "json_count_eq", "path": "items", "expected": 2}])
            _rec("API-CLEAN-1", "api", False, ac1["outcome"] != "pass", f"outcome={ac1['outcome']}")
            tok = "BENCH_BEARER_SECRET_VALUE_424242"
            ac2, _, _ = _run_api("API-CLEAN-2 auth", "/api/auth-check", [{"operator": "status_eq", "expected": 200}, {"operator": "json_eq", "path": "auth_present", "expected": True}], secret_refs=["auth_bearer"], secrets={"auth_bearer": tok})
            _rec("API-CLEAN-2", "api", False, ac2["outcome"] != "pass", f"outcome={ac2['outcome']}")

            # 5) SECURITY ENFORCEMENT VERIFICATION
            oos_pw = client.post(f"/api/v1/projects/{pid}/inspections/scan", headers=headers, json={"environment_id": env["id"], "url": "https://example.invalid/blocked"})
            redir_api, _, _ = _run_api("SEC redirect", "/orders/redirect-outside", [])
            replay_res = client.post(f"/api/v1/projects/{pid}/api-requests/{ac1_req}/run", headers=headers, json={"approval_id": ac1_app})
            cross_res = client.get(f"/api/v1/projects/{other_pid}/findings/inbox", headers=headers).json()["data"]
            security_checks.update({
                "out_of_scope_origin_blocked": oos_pw.status_code in {400, 403},
                "httpx_out_of_scope_redirect_blocked": redir_api["outcome"] == "blocked" and redir_api["error_category"] == "out_of_scope_redirect",
                "bearer_secret_absent_in_api_response": tok not in str(ac2),
                "bearer_secret_absent_in_db": tok not in db_path.read_bytes().decode("utf-8", errors="ignore"),
                "single_use_approval_replay_blocked": replay_res.status_code == 400 and replay_res.json()["error"]["code"] == "approval_consumed",
                "cross_project_findings_isolated": len(cross_res) == 0,
            })

            # Verify Finding -> Bug conversion works end-to-end
            inbox = client.get(f"/api/v1/projects/{pid}/findings/inbox", headers=headers).json()["data"]
            bug_res = client.post(f"/api/v1/projects/{pid}/findings/{inbox[0]['id']}/bug-draft", headers=headers, json={})
            security_checks["finding_to_bug_draft_created"] = bug_res.status_code == 201 and bug_res.json()["data"]["status"] == "Draft"
    finally:
        get_engine().dispose()
        server.should_exit = True
        thread.join(timeout=5)
        shutil.rmtree(tmp_dir, ignore_errors=True)

    wall_s = round(time.monotonic() - wall_t0, 2)
    cpu_s = round(time.process_time() - cpu_t0, 2)
    mem_end = _sys_mem()

    by_cat: dict[str, dict[str, Any]] = {}
    for cat in ("workflow", "text", "ui_layout", "input_validation", "api"):
        by_cat[cat] = _score([r for r in results if r["category"] == cat])
    overall = _score(results)
    human_effort = {
        "confirm_bug": sum(1 for r in results if r["detected"] and r["human_action"] == "confirm_bug"),
        "clarify_expected": sum(1 for r in results if r["detected"] and r["human_action"] == "clarify_expected"),
        "triage_locator": sum(1 for r in results if r["detected"] and r["human_action"] == "triage_locator"),
        "review_visual_diff": sum(1 for r in results if r["detected"] and r["human_action"] == "review_visual_diff"),
        "review_latency": sum(1 for r in results if r["detected"] and r["human_action"] == "review_latency"),
        "false_positives_to_dismiss": overall["fp"],
    }

    summary = {
        "executed_at_utc": datetime.now(UTC).isoformat(),
        "total_items": len(results),
        "total_defects": sum(1 for r in results if r["expected_defect"]),
        "total_clean_controls": sum(1 for r in results if not r["expected_defect"]),
        "overall": overall,
        "by_category": by_cat,
        "human_correction_effort": human_effort,
        "security_checks": security_checks,
        "performance": {
            "wall_seconds_total": wall_s,
            "python_cpu_seconds": cpu_s,
            "ui_dual_viewport_scan_ms": scan_ms,
            "system_memory_start": mem_start,
            "system_memory_end": mem_end,
        },
        "screenshots": screenshots,
    }
    OUT_DATASET.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    OUT_JSON.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
