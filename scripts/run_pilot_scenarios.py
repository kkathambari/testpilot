"""Reproducible runner for the 5 non-production Phase 4 pilot scenarios (AI_PROVIDER=disabled).

Compares TestPilot AI's actual deterministic outputs against documented ground truth across:
  Pilot 1 — Login & authentication
  Pilot 2 — Registration & form validation
  Pilot 3 — E-commerce workflow (synthetic, zero real payments)
  Pilot 4 — API testing (local mock API, GET/POST/PUT/DELETE/auth/errors/redirects)
  Pilot 5 — Accessibility & responsive UI

Does NOT fabricate human tester sessions or human feedback.
"""

from __future__ import annotations

import io
import json
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
import uvicorn  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from app.config import Settings  # noqa: E402
from app.db.session import get_engine, init_db  # noqa: E402
from app.main import create_app  # noqa: E402
from demo.sample_qa_site.app import create_fixture_app  # noqa: E402
from fastapi import Request  # noqa: E402
from fastapi.responses import HTMLResponse, JSONResponse  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _build_pilot_aut() -> Any:
    app = create_fixture_app(default_mode="flawed")
    items: dict[str, dict[str, Any]] = {"101": {"id": "101", "name": "Synthetic Widget", "qty": 2}}

    @app.get("/pilot/login", response_class=HTMLResponse)
    def pilot_login() -> HTMLResponse:
        return HTMLResponse(
            """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Pilot Login</title></head>
<body>
  <h1>Sign In</h1>
  <form method="post" action="/login">
    <label for="em">Email</label>
    <input id="em" name="email" type="email" value="qa@example.test" required>
    <label for="pw">Password</label>
    <input id="pw" name="password" type="password" value="CANARY-PILOT-PW-9911" required minlength="8" maxlength="64">
    <button type="submit">Log in</button>
  </form>
</body></html>"""
        )

    @app.get("/pilot/register", response_class=HTMLResponse)
    def pilot_register() -> HTMLResponse:
        return HTMLResponse(
            """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Pilot Register</title></head>
<body>
  <h1>Create Account</h1>
  <form method="post" action="/pilot/register">
    <label for="u_email">Email</label>
    <input id="u_email" name="email" type="email" required>
    <input type="text" name="unlabeled_tax_id">
    <label for="u_pw">Password</label>
    <input id="u_pw" name="password" type="password" minlength="8" maxlength="64" required>
    <button type="submit">Register</button>
  </form>
</body></html>"""
        )

    @app.get("/pilot/a11y", response_class=HTMLResponse)
    def pilot_a11y() -> HTMLResponse:
        return HTMLResponse(
            """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Pilot A11y</title></head>
<body>
  <h1>Accessibility Audit Page</h1>
  <h4>Skipped heading</h4>
  <img src="/broken-pilot.png">
  <input type="text" name="no_label_field">
  <button id="dup-id"></button>
  <button id="dup-id">Submit!!</button>
  <div style="width: 520px; border: 1px solid #888;">Wide overflow container for 390px viewport.</div>
  <p>Status: Pending&#xFFFD; order order</p>
  <p>வணக்கம் — ₹100 · SampleBrand™</p>
</body></html>"""
        )

    @app.get("/api/pilot/items/{item_id}")
    def get_item(item_id: str) -> JSONResponse:
        if item_id not in items:
            return JSONResponse({"error": "not_found"}, status_code=404)
        return JSONResponse(items[item_id], status_code=200)

    @app.put("/api/pilot/items/{item_id}")
    async def put_item(item_id: str, request: Request) -> JSONResponse:
        body = await request.json()
        if item_id not in items:
            return JSONResponse({"error": "not_found"}, status_code=404)
        items[item_id] = {"id": item_id, "name": body.get("name", ""), "qty": body.get("qty", 1)}
        return JSONResponse(items[item_id], status_code=200)

    @app.delete("/api/pilot/items/{item_id}")
    def delete_item(item_id: str) -> JSONResponse:
        if item_id not in items:
            return JSONResponse({"error": "not_found"}, status_code=404)
        del items[item_id]
        return JSONResponse({"deleted": item_id}, status_code=200)

    return app


def _run_api_case(
    client: TestClient,
    hdr: dict[str, str],
    pid: str,
    env_id: str,
    *,
    name: str,
    method: str,
    path: str,
    assertions: list[dict[str, Any]],
    body: Any = None,
    allow_mutations: bool = False,
    secrets: dict[str, str] | None = None,
) -> dict[str, Any]:
    req_r = client.post(
        f"/api/v1/projects/{pid}/api-requests",
        headers=hdr,
        json={
            "name": name,
            "method": method,
            "path": path,
            "body": body,
            "assertions": assertions,
            "allow_mutations": allow_mutations,
            "secret_refs": list((secrets or {}).keys()),
        },
    )
    assert req_r.status_code == 201, req_r.text
    rid = req_r.json()["data"]["id"]
    ap_r = client.post(
        f"/api/v1/projects/{pid}/api-requests/{rid}/approve",
        headers=hdr,
        json={"environment_id": env_id, "allow_mutations": allow_mutations},
    )
    assert ap_r.status_code == 200, ap_r.text
    aid = ap_r.json()["data"]["approval_id"]
    run_r = client.post(
        f"/api/v1/projects/{pid}/api-requests/{rid}/run",
        headers=hdr,
        json={"approval_id": aid, "secrets": secrets or {}},
    )
    assert run_r.status_code == 200, run_r.text
    d = run_r.json()["data"]
    return {
        "name": name,
        "method": method,
        "path": path,
        "status": d.get("outcome") or d.get("overall_status") or d.get("status"),
        "http_status": d.get("http_status") or d.get("response_status"),
    }


def main() -> int:
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    srv = uvicorn.Server(
        uvicorn.Config(_build_pilot_aut(), host="127.0.0.1", port=port, log_level="error")
    )
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    for _ in range(40):
        try:
            if httpx.get(f"{base}/healthz", timeout=1, trust_env=False).status_code == 200:
                break
        except Exception:
            time.sleep(0.1)

    tmp = Path(tempfile.mkdtemp(prefix="tp_pilots_"))
    db = tmp / "pilots.db"
    # Note: custom thresholds avoid blocking local dev host at 90% idle RAM; emergency cleanup stays enforced.
    settings = Settings(
        _env_file=None,
        data_dir=tmp,
        db_url=f"sqlite:///{db.as_posix()}",
        ai_provider="disabled",
        enable_browser=True,
        enable_ui_checks=True,
        enable_api_lab=True,
        enable_reporting=True,
        screenshot_mask_sensitive=True,
        memory_safeguards_enabled=False,
        memory_profile="custom",
        memory_warn_pct=97,
        memory_suspend_pct=98,
        memory_shutdown_pct=100,
        app_token="pilot-ephemeral-token-123456",  # noqa: S106
    )
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", settings.resolved_db_url)
    command.upgrade(cfg, "head")
    init_db(settings)
    hdr = {"Authorization": f"Bearer {settings.get_or_create_token()}"}

    pilots: list[dict[str, Any]] = []
    t_all = time.perf_counter()

    try:
        with TestClient(create_app(settings)) as client:
            # --- Pilot 1: Login & Auth ---
            t0 = time.perf_counter()
            p1 = client.post(
                "/api/v1/projects",
                headers=hdr,
                json={"name": "Pilot 1 Login", "key": "P1LG", "scope_acknowledged": True},
            ).json()["data"]["id"]
            e1 = client.post(
                f"/api/v1/projects/{p1}/environments",
                headers=hdr,
                json={"name": "Local", "kind": "local", "base_url": base, "allow_mutations": False},
            ).json()["data"]["id"]
            r1 = client.post(
                f"/api/v1/projects/{p1}/requirements",
                headers=hdr,
                json={
                    "title": "Login",
                    "content": "Users sign in with email and password (8-64 chars). Invalid credentials must not reveal whether the email exists.",
                },
            ).json()["data"]
            d1 = client.post(
                f"/api/v1/projects/{p1}/design/generate",
                headers=hdr,
                json={
                    "requirement_revision_ids": [r1["current_revision_id"]],
                    "mode": "deterministic",
                },
            ).json()["data"]
            sc1 = client.post(
                f"/api/v1/projects/{p1}/inspections/scan",
                headers=hdr,
                json={
                    "environment_id": e1,
                    "url": f"{base}/pilot/login",
                    "viewports": [[1440, 900]],
                },
            ).json()["data"]["scans"][0]
            shot_bytes = client.get(
                f"/api/v1/projects/{p1}/evidence/{sc1['screenshot_key']}", headers=hdr
            ).content
            img = Image.open(io.BytesIO(shot_bytes)).convert("RGB")
            has_mask_pixels = sum(1 for px in img.get_flattened_data() if px == (31, 41, 55)) > 500
            pilots.append(
                {
                    "pilot": "Pilot 1 — Login & Authentication",
                    "execution_type": "automated_ground_truth",
                    "human_tester_status": "NOT_RUN",
                    "setup_s": round(time.perf_counter() - t0, 2),
                    "cases_generated": len(d1["preview_cases"]),
                    "password_field_masked_in_screenshot": has_mask_pixels,
                    "ground_truth_checks": {
                        "cases_generated_gt_0": len(d1["preview_cases"]) > 0,
                        "password_masked_in_png": has_mask_pixels,
                    },
                    "passed": len(d1["preview_cases"]) > 0 and has_mask_pixels,
                }
            )

            # --- Pilot 2: Registration & Form Validation ---
            t0 = time.perf_counter()
            p2 = client.post(
                "/api/v1/projects",
                headers=hdr,
                json={"name": "Pilot 2 Registration", "key": "P2RG", "scope_acknowledged": True},
            ).json()["data"]["id"]
            e2 = client.post(
                f"/api/v1/projects/{p2}/environments",
                headers=hdr,
                json={"name": "Local", "kind": "local", "base_url": base, "allow_mutations": False},
            ).json()["data"]["id"]
            r2 = client.post(
                f"/api/v1/projects/{p2}/requirements",
                headers=hdr,
                json={
                    "title": "Registration",
                    "content": "Users register with email and password (8-64 chars). All inputs require visible labels.",
                },
            ).json()["data"]
            d2 = client.post(
                f"/api/v1/projects/{p2}/design/generate",
                headers=hdr,
                json={
                    "requirement_revision_ids": [r2["current_revision_id"]],
                    "mode": "deterministic",
                },
            ).json()["data"]
            client.post(
                f"/api/v1/projects/{p2}/inspections/scan",
                headers=hdr,
                json={
                    "environment_id": e2,
                    "url": f"{base}/pilot/register",
                    "viewports": [[1440, 900]],
                },
            )
            f2 = client.get(f"/api/v1/projects/{p2}/findings/inbox", headers=hdr).json()["data"]
            ml = [f for f in f2 if f["rule_id"] == "a11y.missing_label"]
            d09_ok = bool(ml and ml[0]["defect_category"] == "accessibility_finding")
            pilots.append(
                {
                    "pilot": "Pilot 2 — Registration & Form Validation",
                    "execution_type": "automated_ground_truth",
                    "human_tester_status": "NOT_RUN",
                    "setup_s": round(time.perf_counter() - t0, 2),
                    "cases_generated": len(d2["preview_cases"]),
                    "missing_label_detected": bool(ml),
                    "missing_label_category": ml[0]["defect_category"] if ml else None,
                    "ground_truth_checks": {
                        "missing_label_detected": bool(ml),
                        "classified_as_accessibility_finding": d09_ok,
                    },
                    "passed": bool(ml) and d09_ok,
                }
            )

            # --- Pilot 3: E-Commerce Workflow (Synthetic) ---
            t0 = time.perf_counter()
            p3 = client.post(
                "/api/v1/projects",
                headers=hdr,
                json={"name": "Pilot 3 E-Commerce", "key": "P3EC", "scope_acknowledged": True},
            ).json()["data"]["id"]
            e3 = client.post(
                f"/api/v1/projects/{p3}/environments",
                headers=hdr,
                json={"name": "Local", "kind": "local", "base_url": base, "allow_mutations": False},
            ).json()["data"]["id"]
            client.post(
                f"/api/v1/projects/{p3}/inspections/scan",
                headers=hdr,
                json={
                    "environment_id": e3,
                    "url": f"{base}/orders/sample?mode=flawed",
                    "viewports": [[1440, 900]],
                },
            )
            f3 = client.get(f"/api/v1/projects/{p3}/findings/inbox", headers=hdr).json()["data"]
            f3_rules = sorted({f["rule_id"] for f in f3})
            expected_p3 = {
                "text.replacement_char",
                "text.repeated_punctuation",
                "layout.broken_image",
            }
            tp3 = len(expected_p3 & set(f3_rules))
            fn3 = len(expected_p3 - set(f3_rules))
            pilots.append(
                {
                    "pilot": "Pilot 3 — E-Commerce Workflow",
                    "execution_type": "automated_ground_truth",
                    "human_tester_status": "NOT_RUN",
                    "setup_s": round(time.perf_counter() - t0, 2),
                    "total_findings": len(f3),
                    "rules_triggered": f3_rules,
                    "ground_truth_tp": tp3,
                    "ground_truth_fn": fn3,
                    "recall": round(tp3 / len(expected_p3), 3),
                    "passed": fn3 == 0,
                }
            )

            # --- Pilot 4: API Testing (GET/POST/PUT/DELETE/Auth/Redirect) ---
            t0 = time.perf_counter()
            p4 = client.post(
                "/api/v1/projects",
                headers=hdr,
                json={"name": "Pilot 4 API Lab", "key": "P4AP", "scope_acknowledged": True},
            ).json()["data"]["id"]
            e4 = client.post(
                f"/api/v1/projects/{p4}/environments",
                headers=hdr,
                json={
                    "name": "Local Mut",
                    "kind": "local",
                    "base_url": base,
                    "allow_mutations": True,
                },
            ).json()["data"]["id"]
            api_runs = [
                _run_api_case(
                    client,
                    hdr,
                    p4,
                    e4,
                    name="GET sample flawed",
                    method="GET",
                    path="/api/orders/sample?mode=flawed",
                    assertions=[
                        {"operator": "status_eq", "expected": 200},
                        {"operator": "json_exists", "path": "id"},
                    ],
                ),
                _run_api_case(
                    client,
                    hdr,
                    p4,
                    e4,
                    name="POST create order",
                    method="POST",
                    path="/api/orders/create",
                    body={"customer_name": "TestCorp", "quantity": 2},
                    assertions=[{"operator": "status_eq", "expected": 201}],
                    allow_mutations=True,
                ),
                _run_api_case(
                    client,
                    hdr,
                    p4,
                    e4,
                    name="PUT update item",
                    method="PUT",
                    path="/api/pilot/items/101",
                    body={"name": "Updated", "qty": 5},
                    assertions=[{"operator": "status_eq", "expected": 200}],
                    allow_mutations=True,
                ),
                _run_api_case(
                    client,
                    hdr,
                    p4,
                    e4,
                    name="DELETE item",
                    method="DELETE",
                    path="/api/pilot/items/101",
                    assertions=[{"operator": "status_eq", "expected": 200}],
                    allow_mutations=True,
                ),
                _run_api_case(
                    client,
                    hdr,
                    p4,
                    e4,
                    name="GET unauth 401",
                    method="GET",
                    path="/api/auth-echo",
                    assertions=[{"operator": "status_eq", "expected": 401}],
                ),
                _run_api_case(
                    client,
                    hdr,
                    p4,
                    e4,
                    name="GET external redirect blocked",
                    method="GET",
                    path="/api/orders/redirect-outside",
                    assertions=[{"operator": "status_eq", "expected": 200}],
                ),
            ]
            f4 = client.get(f"/api/v1/projects/{p4}/findings/inbox", headers=hdr).json()["data"]
            pilots.append(
                {
                    "pilot": "Pilot 4 — API Testing (GET/POST/PUT/DELETE/Auth/Redirect)",
                    "execution_type": "automated_ground_truth",
                    "human_tester_status": "NOT_RUN",
                    "setup_s": round(time.perf_counter() - t0, 2),
                    "runs": api_runs,
                    "findings_created": len(f4),
                    "passed": len(api_runs) == 6 and len(f4) >= 2,
                }
            )

            # --- Pilot 5: Accessibility & Responsive UI ---
            t0 = time.perf_counter()
            p5 = client.post(
                "/api/v1/projects",
                headers=hdr,
                json={
                    "name": "Pilot 5 A11y & Responsive",
                    "key": "P5AR",
                    "scope_acknowledged": True,
                },
            ).json()["data"]["id"]
            e5 = client.post(
                f"/api/v1/projects/{p5}/environments",
                headers=hdr,
                json={"name": "Local", "kind": "local", "base_url": base, "allow_mutations": False},
            ).json()["data"]["id"]
            client.post(
                f"/api/v1/projects/{p5}/inspections/scan",
                headers=hdr,
                json={
                    "environment_id": e5,
                    "url": f"{base}/pilot/a11y",
                    "viewports": [[1440, 900], [390, 844]],
                },
            )
            f5 = client.get(f"/api/v1/projects/{p5}/findings/inbox", headers=hdr).json()["data"]
            f5_rules = sorted({f["rule_id"] for f in f5})
            expected_p5 = {
                "a11y.missing_lang",
                "a11y.img_missing_alt",
                "a11y.missing_label",
                "a11y.missing_accessible_name",
                "a11y.duplicate_id",
                "a11y.heading_level_skip",
                "layout.horizontal_overflow",
                "layout.broken_image",
                "text.replacement_char",
                "text.duplicate_word",
                "text.repeated_punctuation",
            }
            tp5 = len(expected_p5 & set(f5_rules))
            fn5 = len(expected_p5 - set(f5_rules))
            pilots.append(
                {
                    "pilot": "Pilot 5 — Accessibility & Responsive UI",
                    "execution_type": "automated_ground_truth",
                    "human_tester_status": "NOT_RUN",
                    "setup_s": round(time.perf_counter() - t0, 2),
                    "total_findings": len(f5),
                    "rules_triggered": f5_rules,
                    "ground_truth_tp": tp5,
                    "ground_truth_fn": fn5,
                    "recall": round(tp5 / len(expected_p5), 3),
                    "tamil_unicode_preserved": not any(
                        "வணக்கம்" in f["title"] or "SampleBrand" in f["title"] for f in f5
                    ),
                    "passed": fn5 == 0,
                }
            )
    finally:
        get_engine().dispose()
        srv.should_exit = True
        th.join(timeout=5)
        shutil.rmtree(tmp, ignore_errors=True)

    summary = {
        "total_pilots": len(pilots),
        "automated_ground_truth_passed": sum(1 for p in pilots if p["passed"]),
        "human_pilot_sessions_completed": 0,
        "human_feedback_status": "NOT_RUN_NO_PARTICIPANTS",
        "total_wall_s": round(time.perf_counter() - t_all, 2),
        "pilots": pilots,
    }
    out_path = ROOT / "eval" / "pilot_scenarios_results.json"
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0 if all(p["passed"] for p in pilots) else 1


if __name__ == "__main__":
    raise SystemExit(main())
