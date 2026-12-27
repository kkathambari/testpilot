"""Frozen 54-scenario BLIND HOLDOUT evaluation (SRS v2.0 RC Priority 2).

STRICT BLIND PROTOCOL:
- Computes and stores SHA-256 hashes of all rule files in app/inspections/ BEFORE evaluation.
- Runs 54 previously unseen labeled scenarios across 7 categories.
- Does NOT tune any rule against the holdout results. Reports raw TP/FP/FN/TN/P/R/F1 honestly.
"""

from __future__ import annotations

import hashlib
import json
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

OUT_DATASET = Path("eval/blind_holdout_dataset.json")
OUT_RESULTS = Path("eval/blind_holdout_results.json")


def _hash_frozen_rules() -> dict[str, str]:
    hashes: dict[str, str] = {}
    for p in sorted(Path("app/inspections").glob("*.py")):
        hashes[p.as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return hashes


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _build_holdout_app() -> FastAPI:
    app = FastAPI(title="Blind Holdout AUT", version="1.0.0")

    def _page(title: str, body: str, extra_css: str = "") -> HTMLResponse:
        return HTMLResponse(
            f"""<!doctype html><html lang="en"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>{title}</title>
<style>body{{font-family:system-ui,sans-serif;margin:16px;}}{extra_css}</style></head>
<body>{body}</body></html>"""
        )

    @app.get("/healthz")
    def hz() -> dict[str, str]:
        return {"status": "ok"}

    # 1) Workflow pages
    @app.get("/cart", response_class=HTMLResponse)
    def cart_ok() -> HTMLResponse:
        return _page("Cart", '<h1>Shopping Cart</h1><a href="/checkout">Proceed to Checkout</a><span data-testid="cart-count">2</span>')

    @app.get("/checkout", response_class=HTMLResponse)
    def checkout() -> HTMLResponse:
        return _page("Checkout", '<h1>Checkout Summary</h1><button type="button">Place Order</button>')

    @app.get("/checkout-stale", response_class=HTMLResponse)
    def checkout_stale() -> HTMLResponse:
        return _page("Cart", '<h1>Shopping Cart</h1><p>Stayed on cart unexpectedly.</p>')

    @app.get("/checkout-redir-login")
    def checkout_redir() -> RedirectResponse:
        return RedirectResponse("/session-expired", status_code=302)

    @app.get("/session-expired", response_class=HTMLResponse)
    def sess_exp() -> HTMLResponse:
        return _page("Expired", "<h1>Please sign in again</h1>")

    @app.get("/broken-cta", response_class=HTMLResponse)
    def broken_cta() -> HTMLResponse:
        return _page("Pay", '<h1>Payment</h1><button type="button" disabled>Confirm Pay</button>')

    @app.get("/broken-link", response_class=HTMLResponse)
    def broken_link() -> HTMLResponse:
        return _page("Menu", '<h1>Account</h1><a href="/missing-route">Billing History</a>')

    # 2) Unseen extra/missing characters + text/formatting
    @app.get("/holdout/text", response_class=HTMLResponse)
    def holdout_text() -> HTMLResponse:
        return _page(
            "Holdout Text",
            """
            <h1>Invoice Summary##</h1>
            <p>Account Alert!!!</p>
            <p>Retry?? Now</p>
            <p>PayNow~</p>
            <p>Reference|Code</p>
            <p>Status: Syncing\uFFFD complete</p>
            <p>Error Error occurred</p>
            <p style="white-space:pre;">Shipping  Fee</p>
            <p>Please login to portal</p>
            <p>sign IN</p>
            <p>  leading trailing  </p>
            <p>Ordr Dtails</p>
            <button type="button">Update</button>
            <p>தமிழ் மற்றும் English supported</p>
            <p>Totals: €45.00 · ₹999 · $12.50</p>
            <p>Acme® Cloud™ — Build 2.4</p>
            <p>Ref: INV-2026-0098</p>
            <p>Special!! Deal</p>
            """,
        )

    # 3) Responsive UI defects (desktop clean, tablet-only 768, mobile-only 390)
    @app.get("/holdout/ui", response_class=HTMLResponse)
    def holdout_ui() -> HTMLResponse:
        return _page(
            "Holdout UI",
            """
            <header class="sticky"><h1>Dashboard</h1></header>
            <div class="tablet-wide">Tablet-only wide panel (900px)</div>
            <div class="mobile-wide">Mobile-only wide panel (500px)</div>
            <span class="badge">PRO PLAN EXTENDED BADGE TEXT</span>
            <img src="/assets/no-such-logo.png" alt="Company logo" />
            <input type="text" name="tax_number" />
            <button type="button" class="offscreen-mob">Continue</button>
            """,
            extra_css="""
              .sticky { position: sticky; top: 0; background: #fff; }
              .tablet-wide { width: 900px; }
              .mobile-wide { width: 500px; }
              .badge { display: inline-block; width: 60px; overflow: hidden; white-space: nowrap; }
              .offscreen-mob { position: relative; left: 420px; }
            """,
        )

    @app.get("/holdout/ui-clean", response_class=HTMLResponse)
    def holdout_ui_clean() -> HTMLResponse:
        return _page(
            "Holdout Clean",
            """
            <header style="position:sticky;top:0;background:#fff;"><h1>Clean Portal</h1></header>
            <main>
              <label for="ok_user">Full Name</label>
              <input id="ok_user" name="ok_user" type="text" required maxlength="30" />
              <p>Welcome, A. B. Kumar — Order #4021 (₹250)</p>
              <button type="button">Submit</button>
            </main>
            """,
        )

    @app.get("/holdout/visual-dynamic", response_class=HTMLResponse)
    def holdout_vis_dyn() -> HTMLResponse:
        return _page(
            "Holdout Clean",
            """
            <header style="position:sticky;top:0;background:#fff;"><h1>Clean Portal</h1></header>
            <main>
              <label for="ok_user">Full Name</label>
              <input id="ok_user" name="ok_user" type="text" required maxlength="30" />
              <p>Welcome, A. B. Kumar — Order #9999 (₹250)</p>
              <button type="button">Submit</button>
            </main>
            """,
        )

    # 4) Input validation unseen form
    @app.get("/holdout/form", response_class=HTMLResponse)
    def holdout_form() -> HTMLResponse:
        return _page(
            "Holdout Form",
            """
            <form>
              <label for="h_req">Company</label><input id="h_req" type="text" />
              <label for="h_email">Work Email</label><input id="h_email" type="text" />
              <label for="h_min">Age Min</label><input id="h_min" type="number" max="120" />
              <label for="h_max">Age Max</label><input id="h_max" type="number" min="18" />
              <label for="h_maxlen">Postal</label><input id="h_maxlen" type="text" />
              <label for="h_minlen">Code</label><input id="h_minlen" type="text" />
              <label for="h_good_txt">Good Text</label><input id="h_good_txt" type="text" required maxlength="15" />
              <label for="h_good_num">Good Num</label><input id="h_good_num" type="number" min="10" max="50" />
            </form>
            """,
        )

    # 5) API unseen endpoints
    @app.get("/api/h/nested-missing")
    def api_nested_missing() -> JSONResponse:
        return JSONResponse({"data": {"user": {"name": "Sam"}}}, status_code=200)

    @app.get("/api/h/str-int")
    def api_str_int() -> JSONResponse:
        return JSONResponse({"count": "42"}, status_code=200)

    @app.get("/api/h/float-str")
    def api_float_str() -> JSONResponse:
        return JSONResponse({"label": 99.5}, status_code=200)

    @app.get("/api/h/not-found")
    def api_404() -> JSONResponse:
        return JSONResponse({"error": "missing"}, status_code=404)

    @app.get("/api/h/malformed")
    def api_malformed() -> Response:
        return Response(content='{"a": 1', media_type="application/json", status_code=200)

    @app.get("/api/h/hdr-missing")
    def api_hdr_missing() -> JSONResponse:
        return JSONResponse({"ok": True}, status_code=200)

    @app.get("/api/h/hdr-wrong")
    def api_hdr_wrong() -> JSONResponse:
        return JSONResponse({"ok": True}, status_code=200, headers={"X-Version": "v1"})

    @app.get("/api/h/arr-short")
    def api_arr_short() -> JSONResponse:
        return JSONResponse({"roles": ["viewer"]}, status_code=200)

    @app.get("/api/h/healthy")
    def api_healthy(request: Request) -> JSONResponse:
        del request
        return JSONResponse(
            {"data": {"user": {"id": 7}}, "roles": ["admin", "qa"], "ok": True},
            status_code=200,
            headers={"X-Version": "v2"},
        )

    @app.get("/api/h/auth")
    def api_auth(request: Request) -> JSONResponse:
        auth = request.headers.get("authorization", "")
        if not auth.startswith("Bearer ") or len(auth) < 10:
            return JSONResponse({"error": "denied"}, status_code=401)
        return JSONResponse({"ok": True}, status_code=200)

    return app


def _metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    tp = sum(1 for r in rows if r["expected_defect"] and r["detected"])
    fn = sum(1 for r in rows if r["expected_defect"] and not r["detected"])
    fp = sum(1 for r in rows if not r["expected_defect"] and r["detected"])
    tn = sum(1 for r in rows if not r["expected_defect"] and not r["detected"])
    p = round(tp / (tp + fp) * 100, 1) if (tp + fp) else None
    r = round(tp / (tp + fn) * 100, 1) if (tp + fn) else None
    f1 = round(2 * p * r / (p + r), 1) if (p is not None and r is not None and (p + r) > 0) else None
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "precision_pct": p, "recall_pct": r, "f1_pct": f1}


def main() -> None:
    frozen_hashes = _hash_frozen_rules()
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(_build_holdout_app(), host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(40):
        try:
            if httpx.get(f"{base}/healthz", timeout=1, trust_env=False).status_code == 200:
                break
        except Exception:
            time.sleep(0.1)

    tmp = Path(tempfile.mkdtemp(prefix="tp_blind_"))
    db = tmp / "testpilot.db"
    settings = Settings(
        data_dir=tmp,
        db_url=f"sqlite:///{db.as_posix()}",
        ai_provider="disabled",
        enable_browser=True,
        enable_ui_checks=True,
        enable_api_lab=True,
        enable_reporting=True,
        app_token="blind-holdout-ephemeral-token",  # noqa: S106
    )
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.resolved_db_url)
    command.upgrade(cfg, "head")
    init_db(settings)
    hdr = {"Authorization": f"Bearer {settings.get_or_create_token()}"}

    records: list[dict[str, Any]] = []

    def _r(sid: str, cat: str, exp: bool, det: bool, desc: str, effort: str = "none") -> None:
        records.append({"id": sid, "category": cat, "expected_defect": exp, "detected": det, "desc": desc, "manual_effort": effort})

    try:
        with TestClient(create_app(settings)) as client:
            pid = client.post("/api/v1/projects", headers=hdr, json={"name": "Blind", "key": "BLND", "scope_acknowledged": True}).json()["data"]["id"]
            env_id = client.post(
                f"/api/v1/projects/{pid}/environments",
                headers=hdr,
                json={"name": "Holdout", "kind": "local", "base_url": base, "allow_mutations": False, "authorization_note": "Blind holdout fixture"},
            ).json()["data"]["id"]

            # 1) WORKFLOW (8 scenarios: 6 defects + 2 clean)
            def _wf(name: str, steps: list[dict[str, Any]]) -> dict[str, Any]:
                wf = client.post(f"/api/v1/projects/{pid}/workflows", headers=hdr, json={"title": name, "plan": {"schema_version": 1, "adapter": "web", "name": name, "steps": steps}}).json()["data"]
                ap = client.post(f"/api/v1/projects/{pid}/workflows/{wf['id']}/approve", headers=hdr, json={"environment_id": env_id}).json()["data"]
                return client.post(f"/api/v1/projects/{pid}/workflows/{wf['id']}/run", headers=hdr, json={"approval_id": ap["approval_id"], "headless": True}).json()["data"]

            _r("H-WF-01", "workflow", True, _wf("stale page", [{"action": "navigate", "path": "/checkout-stale"}, {"action": "assert_visible", "locator": {"by": "role", "role": "heading", "value": "Checkout Summary"}}])["outcome"] == "fail", "Stale page heading mismatch", "confirm_bug")
            _r("H-WF-02", "workflow", True, _wf("redirect mismatch", [{"action": "navigate", "path": "/checkout-redir-login"}, {"action": "assert_url", "expected": "/checkout"}])["outcome"] == "fail", "Redirected to /session-expired", "confirm_bug")
            _r("H-WF-03", "workflow", True, _wf("missing cta", [{"action": "navigate", "path": "/checkout"}, {"action": "assert_visible", "locator": {"by": "role", "role": "button", "value": "Apply Coupon"}}])["outcome"] == "fail", "Missing confirmation element", "confirm_bug")
            _r("H-WF-04", "workflow", True, _wf("disabled button", [{"action": "navigate", "path": "/broken-cta"}, {"action": "click", "locator": {"by": "role", "role": "button", "value": "Confirm Pay"}, "timeout_ms": 2000}])["outcome"] in {"blocked", "fail"}, "Disabled expected CTA", "triage_blocker")
            _r("H-WF-05", "workflow", True, _wf("broken link", [{"action": "navigate", "path": "/broken-link"}, {"action": "click", "locator": {"by": "role", "role": "link", "value": "Billing History"}}, {"action": "assert_visible", "locator": {"by": "role", "role": "heading", "value": "Billing"}}])["outcome"] == "fail", "Broken link 404 page", "confirm_bug")
            _r("H-WF-06", "workflow", True, _wf("missing locator", [{"action": "navigate", "path": "/cart"}, {"action": "click", "locator": {"by": "role", "role": "button", "value": "Ghost"}}])["outcome"] in {"blocked", "fail"}, "Missing locator classified blocked", "triage_blocker")
            _r("H-WF-C1", "workflow", False, _wf("cart to checkout", [{"action": "navigate", "path": "/cart"}, {"action": "click", "locator": {"by": "role", "role": "link", "value": "Proceed to Checkout"}}, {"action": "assert_visible", "locator": {"by": "role", "role": "heading", "value": "Checkout Summary"}}])["outcome"] != "pass", "Clean cart->checkout flow")
            _r("H-WF-C2", "workflow", False, _wf("cart count visible", [{"action": "navigate", "path": "/cart"}, {"action": "assert_text", "locator": {"by": "test_id", "value": "cart-count"}, "expected": "2"}])["outcome"] != "pass", "Clean cart badge text")

            # 2) EXTRA/MISSING CHARACTERS (8) + 3) TEXT & FORMATTING (8)
            txt_scan = client.post(
                f"/api/v1/projects/{pid}/inspections/scan",
                headers=hdr,
                json={
                    "environment_id": env_id,
                    "url": f"{base}/holdout/text",
                    "viewports": [[1440, 900]],
                    "allowlisted_terms": ["Special!! Deal"],
                    "preferred_terms": {"login": "Sign in"},
                },
            ).json()["data"]["scans"][0]
            tf = txt_scan["text_findings"]

            def _tf(sub: str, rid: str | None = None) -> bool:
                return any(sub.lower() in (f["excerpt"] + " " + f["title"]).lower() and (rid is None or f["rule_id"] == rid) for f in tf)

            _r("H-CH-01", "extra_missing_chars", True, _tf("Invoice Summary##"), "Invoice Summary##", "clarify_expected")
            _r("H-CH-02", "extra_missing_chars", True, _tf("Account Alert!!!"), "Account Alert!!!", "clarify_expected")
            _r("H-CH-03", "extra_missing_chars", True, _tf("Retry??"), "Retry?? Now", "clarify_expected")
            _r("H-CH-04", "extra_missing_chars", True, _tf("PayNow~"), "PayNow~", "clarify_expected")
            _r("H-CH-05", "extra_missing_chars", True, _tf("Reference|Code"), "Reference|Code (embedded pipe)", "clarify_expected")
            _r("H-CH-06", "extra_missing_chars", True, _tf("\uFFFD", "text.replacement_char"), "Replacement char U+FFFD", "confirm_bug")
            _r("H-CH-07", "extra_missing_chars", True, _tf("Ordr Dtails"), "Typo/missing chars without dictionary (expect FN honestly)", "manual_review")
            _r("H-CH-C1", "extra_missing_chars", False, _tf("Totals: €45.00"), "Valid currency symbols € ₹ $")

            _r("H-TX-01", "text_formatting", True, _tf("Error Error", "text.duplicate_word"), "Duplicate word 'Error Error'", "confirm_bug")
            _r("H-TX-02", "text_formatting", True, _tf("Shipping  Fee", "text.repeated_whitespace"), "Rendered double space", "clarify_expected")
            _r("H-TX-03", "text_formatting", True, _tf("login", "text.terminology_preference"), "Glossary mismatch 'login'", "clarify_expected")
            _r("H-TX-04", "text_formatting", True, _tf("sign IN"), "Mixed-case 'sign IN' (no rule — expect FN honestly)", "manual_review")
            _r("H-TX-05", "text_formatting", True, _tf("leading trailing"), "Leading/trailing spaces (trimmed by HTML — expect FN honestly)", "manual_review")
            _r("H-TX-C1", "text_formatting", False, _tf("தமிழ்"), "Tamil + English text preserved")
            _r("H-TX-C2", "text_formatting", False, _tf("Acme®"), "Trademark ® ™ preserved")
            _r("H-TX-C3", "text_formatting", False, _tf("INV-2026-0098"), "Clean hyphenated ID")

            # 4) RESPONSIVE UI (8)
            ui_scan = client.post(
                f"/api/v1/projects/{pid}/inspections/scan",
                headers=hdr,
                json={"environment_id": env_id, "url": f"{base}/holdout/ui", "viewports": [[1440, 900], [768, 1024], [390, 844]]},
            ).json()["data"]["scans"]
            uv = {s["viewport"]: {f["rule_id"] for f in s["layout_findings"]} for s in ui_scan}
            _r("H-UI-01", "responsive_ui", True, "layout.horizontal_overflow" in uv["390x844"], "Overflow at 390x844", "confirm_bug")
            _r("H-UI-02", "responsive_ui", True, "layout.horizontal_overflow" in uv["768x1024"] and "layout.horizontal_overflow" not in uv["1440x900"], "Overflow at 768x1024 only (not 1440)", "confirm_bug")
            _r("H-UI-03", "responsive_ui", True, "layout.clipped_content" in uv["1440x900"], "Clipped badge text", "clarify_expected")
            _r("H-UI-04", "responsive_ui", True, "layout.broken_image" in uv["1440x900"], "Broken logo image", "confirm_bug")
            _r("H-UI-05", "responsive_ui", True, "a11y.missing_label" in uv["1440x900"], "Missing label on tax_number", "confirm_bug")
            _r("H-UI-06", "responsive_ui", True, "layout.control_off_viewport" in uv["390x844"], "Off-viewport Continue button", "confirm_bug")
            _r("H-UI-C1", "responsive_ui", False, "layout.horizontal_overflow" in uv["1440x900"], "Desktop 1440x900 has no overflow")
            ui_clean = client.post(
                f"/api/v1/projects/{pid}/inspections/scan",
                headers=hdr,
                json={"environment_id": env_id, "url": f"{base}/holdout/ui-clean", "viewports": [[1440, 900]]},
            ).json()["data"]["scans"][0]
            _r("H-UI-C2", "responsive_ui", False, len(ui_clean["layout_findings"]) > 0, "Sticky header clean page has 0 layout findings")

            # 5) INPUT VALIDATION (8)
            def _inp(sel: str, name: str, **kw: Any) -> dict[str, Any]:
                return client.post(
                    f"/api/v1/projects/{pid}/fields/run",
                    headers=hdr,
                    json={"environment_id": env_id, "url": f"{base}/holdout/form", "field_selector": sel, "field_name": name, "allow_submit": False, **kw},
                ).json()["data"]

            _r("H-IN-01", "input_validation", True, _inp("#h_req", "h_req", input_type="text", required=True)["counts"]["fail"] > 0, "Missing required", "confirm_bug")
            _r("H-IN-02", "input_validation", True, _inp("#h_email", "h_email", input_type="email", required=True)["counts"]["fail"] > 0, "Wrong type text vs email", "confirm_bug")
            _r("H-IN-03", "input_validation", True, _inp("#h_min", "h_min", input_type="number", min_num=18, max_num=120)["counts"]["fail"] > 0, "Missing min=18", "confirm_bug")
            _r("H-IN-04", "input_validation", True, _inp("#h_max", "h_max", input_type="number", min_num=18, max_num=120)["counts"]["fail"] > 0, "Missing max=120", "confirm_bug")
            _r("H-IN-05", "input_validation", True, _inp("#h_maxlen", "h_maxlen", input_type="text", max_length=6)["counts"]["fail"] > 0, "Missing maxlength=6", "confirm_bug")
            _r("H-IN-06", "input_validation", True, _inp("#h_minlen", "h_minlen", input_type="text", min_length=4)["counts"]["fail"] > 0, "Missing minlength=4", "confirm_bug")
            _r("H-IN-C1", "input_validation", False, _inp("#h_good_txt", "h_good_txt", input_type="text", required=True, max_length=15)["counts"]["fail"] > 0, "Compliant required+maxlength")
            _r("H-IN-C2", "input_validation", False, _inp("#h_good_num", "h_good_num", input_type="number", min_num=10, max_num=50)["counts"]["fail"] > 0, "Compliant number min/max")

            # 6) API RESPONSE (8)
            def _api(name: str, path: str, asserts: list[dict[str, Any]], srefs: list[str] | None = None, secs: dict[str, str] | None = None) -> dict[str, Any]:
                rq = client.post(f"/api/v1/projects/{pid}/api-requests", headers=hdr, json={"name": name, "method": "GET", "path": path, "secret_refs": srefs or [], "assertions": asserts}).json()["data"]
                ap = client.post(f"/api/v1/projects/{pid}/api-requests/{rq['id']}/approve", headers=hdr, json={"environment_id": env_id}).json()["data"]
                return client.post(f"/api/v1/projects/{pid}/api-requests/{rq['id']}/run", headers=hdr, json={"approval_id": ap["approval_id"], "secrets": secs or {}}).json()["data"]

            _r("H-AP-01", "api", True, _api("nested", "/api/h/nested-missing", [{"operator": "json_exists", "path": "data.user.id"}])["outcome"] == "fail", "Missing nested key data.user.id", "confirm_bug")
            _r("H-AP-02", "api", True, _api("str-int", "/api/h/str-int", [{"operator": "json_type", "path": "count", "expected": "number"}])["outcome"] == "fail", "String instead of number", "confirm_bug")
            _r("H-AP-03", "api", True, _api("float-str", "/api/h/float-str", [{"operator": "json_type", "path": "label", "expected": "string"}])["outcome"] == "fail", "Float instead of string", "confirm_bug")
            _r("H-AP-04", "api", True, _api("404", "/api/h/not-found", [{"operator": "status_eq", "expected": 200}])["outcome"] == "fail", "Status 404 vs 200", "confirm_bug")
            _r("H-AP-05", "api", True, _api("malformed", "/api/h/malformed", [{"operator": "json_valid"}])["outcome"] == "fail", "Truncated malformed JSON", "confirm_bug")
            _r("H-AP-06", "api", True, _api("hdr-wrong", "/api/h/hdr-wrong", [{"operator": "header_eq", "path": "X-Version", "expected": "v2"}])["outcome"] == "fail", "Wrong X-Version header", "confirm_bug")
            _r("H-AP-07", "api", True, _api("arr-short", "/api/h/arr-short", [{"operator": "json_count_gte", "path": "roles", "expected": 2}])["outcome"] == "fail", "Array count 1 < 2", "confirm_bug")
            _r("H-AP-C1", "api", False, _api("healthy", "/api/h/healthy", [{"operator": "status_eq", "expected": 200}, {"operator": "json_exists", "path": "data.user.id"}, {"operator": "header_eq", "path": "X-Version", "expected": "v2"}, {"operator": "json_count_eq", "path": "roles", "expected": 2}])["outcome"] != "pass", "Healthy nested JSON API")

            # 7) CLEAN CONTROLS & INTENTIONAL DESIGN VARIATIONS (6)
            vis_dyn = client.post(
                f"/api/v1/projects/{pid}/inspections/scan",
                headers=hdr,
                json={"environment_id": env_id, "url": f"{base}/holdout/visual-dynamic", "viewports": [[1440, 900]]},
            ).json()["data"]["scans"][0]
            bl = client.post(f"/api/v1/projects/{pid}/visual/baselines", headers=hdr, json={"observation_id": ui_clean["observation_id"], "build_label": "clean", "tolerance_percent": 0.5, "masks": [[0, 120, 600, 190]]}).json()["data"]
            masked_diff = client.post(f"/api/v1/projects/{pid}/visual/diffs", headers=hdr, json={"baseline_id": bl["id"], "current_observation_id": vis_dyn["observation_id"]}).json()["data"]
            _r("H-CL-01", "clean_and_variations", False, masked_diff["status"] != "match", f"Dynamic order ID masked visual diff (status={masked_diff['status']}, diff={masked_diff['diff_percent']}%)")
            _r("H-CL-02", "clean_and_variations", False, _tf("Special!! Deal"), "Intentional allowlisted 'Special!! Deal' suppressed")
            _r("H-CL-03", "clean_and_variations", False, len(ui_clean["text_findings"]) > 0, "Clean English+Tamil+ID text page has 0 text findings")
            _r("H-CL-04", "clean_and_variations", False, _api("hdr-missing-ctrl", "/api/h/hdr-missing", [])["outcome"] != "observed", "Empty assertion list returns observed, never fabricated fail/pass")
            _r("H-CL-05", "clean_and_variations", False, _api("auth-ok", "/api/h/auth", [{"operator": "status_eq", "expected": 200}], srefs=["auth_bearer"], secs={"auth_bearer": "HOLDOUT_TOK_99999"})["outcome"] != "pass", "Auth control passes without leak")
            _r("H-CL-06", "clean_and_variations", False, _wf("clean checkout form", [{"action": "navigate", "path": "/holdout/ui-clean"}, {"action": "assert_visible", "locator": {"by": "role", "role": "button", "value": "Submit"}}])["outcome"] != "pass", "Clean responsive form loads")
    finally:
        get_engine().dispose()
        server.should_exit = True
        th.join(timeout=5)
        shutil.rmtree(tmp, ignore_errors=True)

    cats = ["workflow", "extra_missing_chars", "text_formatting", "responsive_ui", "input_validation", "api", "clean_and_variations"]
    by_cat = {c: _metrics([r for r in records if r["category"] == c]) for c in cats}
    overall = _metrics(records)
    report = {
        "executed_at_utc": datetime.now(UTC).isoformat(),
        "rules_frozen_sha256": frozen_hashes,
        "total_scenarios": len(records),
        "total_defects": sum(1 for r in records if r["expected_defect"]),
        "total_clean_controls": sum(1 for r in records if not r["expected_defect"]),
        "overall": overall,
        "by_category": by_cat,
        "false_negatives": [r for r in records if r["expected_defect"] and not r["detected"]],
        "false_positives": [r for r in records if not r["expected_defect"] and r["detected"]],
        "manual_review_effort": {
            "confirm_bug": sum(1 for r in records if r["detected"] and r["manual_effort"] == "confirm_bug"),
            "clarify_expected": sum(1 for r in records if r["detected"] and r["manual_effort"] == "clarify_expected"),
            "triage_blocker": sum(1 for r in records if r["detected"] and r["manual_effort"] == "triage_blocker"),
            "manual_missed_review": sum(1 for r in records if r["expected_defect"] and not r["detected"]),
            "false_positives_to_dismiss": overall["fp"],
        },
    }
    OUT_DATASET.write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")
    OUT_RESULTS.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
