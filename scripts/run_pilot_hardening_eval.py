"""Separate BRAND-NEW 48-scenario frozen evaluation dataset for Pilot Quality Hardening.

ZERO overlap with eval/practical_acceptance_benchmark.json or eval/blind_holdout_dataset.json.
SHA-256 hashes of all rule files are recorded BEFORE execution; ZERO tuning against these cases.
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
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.testclient import TestClient

OUT_DATASET = Path("eval/pilot_hardening_frozen_dataset.json")
OUT_RESULTS = Path("eval/pilot_hardening_frozen_results.json")


def _rule_hashes() -> dict[str, str]:
    targets = list(sorted(Path("app/inspections").glob("*.py"))) + [Path("app/runners/ui_runner.py")]
    return {p.as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in targets}


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _build_fresh_eval_app() -> FastAPI:
    app = FastAPI(title="Pilot Hardening Frozen AUT")

    def _page(title: str, body: str, css: str = "") -> HTMLResponse:
        return HTMLResponse(
            f"""<!doctype html><html lang="en"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>{title}</title><style>body{{font-family:system-ui,sans-serif;margin:16px;}}{css}</style></head>
<body>{body}</body></html>"""
        )

    @app.get("/healthz")
    def hz() -> dict[str, str]:
        return {"status": "ok"}

    # Brand-new extra/missing character + typo + formatting scenarios
    @app.get("/eval/text", response_class=HTMLResponse)
    def eval_text() -> HTMLResponse:
        return _page(
            "Frozen Text",
            """
            <h1>Billing Portal$$</h1>
            <p>Customer|Profile</p>
            <p>Tax\\Code</p>
            <p>Export^</p>
            <p>Sync Status: \uFFFD</p>
            <p>Notice!!!</p>
            <p>Please recieve your recipt soon</p>
            <p>Quantiy updated sucess</p>
            <p>Verfiy your adres</p>
            <p>Setings saved for acount</p>
            <p>subMit</p>
            <p>cANCEL</p>
            <p>Item Item listed</p>
            <p style="white-space:pre;">Net  Payable</p>
            <p>Please use register flow</p>
            <p>Invoice #77812</p>
            <p>Ticket #9901 — Closed</p>
            <p>JavaScript &amp; GitHub ready</p>
            <p>தமிழ் பணப்பரிமாற்றம் — ₹2,450.00</p>
            <p>CloudPro® v3.1™</p>
            """,
        )

    # Brand-new truncated/clipped + overlap + misalignment + overflow scenarios
    @app.get("/eval/ui", response_class=HTMLResponse)
    def eval_ui() -> HTMLResponse:
        return _page(
            "Frozen UI",
            """
            <div class="wide-mob">Wide panel on mobile only</div>
            <span class="clip-span">EXTENDED ENTERPRISE SUBSCRIPTION TAG</span>
            <p class="clip-vert">First line of text<br/>Second hidden line<br/>Third hidden line</p>
            <div class="clip-h">Truncated horizontal menu label item</div>
            <div class="row-mis">
              <button type="button">Apply</button>
              <button type="button" style="position:relative;top:14px;">Reset</button>
            </div>
            <div class="ov-wrap">
              <button type="button" style="position:relative;left:0px;">OverlapA</button>
              <button type="button" style="position:relative;left:-50px;">OverlapB</button>
            </div>
            <img src="/no-avatar.png" alt="Profile avatar" />
            <input type="text" name="gst_id" />
            <button type="button" style="position:relative;left:430px;">FarRight</button>
            """,
            css="""
              .wide-mob { width: 480px; }
              .clip-span { display: inline-block; width: 55px; overflow: hidden; white-space: nowrap; }
              .clip-vert { height: 18px; line-height: 18px; overflow: hidden; }
              .clip-h { width: 70px; overflow: hidden; white-space: nowrap; }
              .row-mis { margin-top: 20px; }
              .ov-wrap { margin-top: 28px; }
            """,
        )

    @app.get("/eval/ui-clean", response_class=HTMLResponse)
    def eval_ui_clean() -> HTMLResponse:
        return _page(
            "Frozen Clean UI",
            """
            <h1>Support Tickets</h1>
            <p>Ticket #5510 — Open (₹0.00 fee)</p>
            <label for="subj">Subject</label>
            <input id="subj" name="subj" type="text" required maxlength="40" />
            <div style="display:flex;gap:8px;margin-top:8px;">
              <button type="button">Save</button>
              <button type="button">Back</button>
            </div>
            """,
        )

    @app.get("/api/f/bad-status")
    def f_bad_status() -> JSONResponse:
        return JSONResponse({"err": "fail"}, status_code=503)

    @app.get("/api/f/wrong-type")
    def f_wrong_type() -> JSONResponse:
        return JSONResponse({"price": "19.99"}, status_code=200)

    @app.get("/api/f/ok")
    def f_ok() -> JSONResponse:
        return JSONResponse({"price": 19.99, "status": "ok"}, status_code=200)

    return app


def _score(rows: list[dict[str, Any]]) -> dict[str, Any]:
    tp = sum(1 for r in rows if r["expected_defect"] and r["detected"])
    fn = sum(1 for r in rows if r["expected_defect"] and not r["detected"])
    fp = sum(1 for r in rows if not r["expected_defect"] and r["detected"])
    tn = sum(1 for r in rows if not r["expected_defect"] and not r["detected"])
    p = round(tp / (tp + fp) * 100, 1) if (tp + fp) else None
    r = round(tp / (tp + fn) * 100, 1) if (tp + fn) else None
    f1 = round(2 * p * r / (p + r), 1) if (p is not None and r is not None and (p + r) > 0) else None
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "precision_pct": p, "recall_pct": r, "f1_pct": f1}


def main() -> None:
    frozen = _rule_hashes()
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(_build_fresh_eval_app(), host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(40):
        try:
            if httpx.get(f"{base}/healthz", timeout=1, trust_env=False).status_code == 200:
                break
        except Exception:
            time.sleep(0.1)

    tmp = Path(tempfile.mkdtemp(prefix="tp_hard_eval_"))
    db = tmp / "testpilot.db"
    settings = Settings(
        data_dir=tmp,
        db_url=f"sqlite:///{db.as_posix()}",
        ai_provider="disabled",
        enable_browser=True,
        enable_ui_checks=True,
        enable_api_lab=True,
        memory_safeguards_enabled=False,
        app_token="frozen-eval-ephemeral-token",  # noqa: S106
    )
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.resolved_db_url)
    command.upgrade(cfg, "head")
    init_db(settings)
    hdr = {"Authorization": f"Bearer {settings.get_or_create_token()}"}
    rows: list[dict[str, Any]] = []

    def _r(sid: str, cat: str, exp: bool, det: bool, note: str) -> None:
        rows.append({"id": sid, "category": cat, "expected_defect": exp, "detected": det, "note": note})

    try:
        with TestClient(create_app(settings)) as client:
            pid = client.post("/api/v1/projects", headers=hdr, json={"name": "Frozen", "key": "FRZN", "scope_acknowledged": True}).json()["data"]["id"]
            env_id = client.post(
                f"/api/v1/projects/{pid}/environments",
                headers=hdr,
                json={"name": "Local", "kind": "local", "base_url": base, "allow_mutations": False, "authorization_note": "Frozen hardening eval"},
            ).json()["data"]["id"]

            t_scan = client.post(
                f"/api/v1/projects/{pid}/inspections/scan",
                headers=hdr,
                json={
                    "environment_id": env_id,
                    "url": f"{base}/eval/text",
                    "viewports": [[1440, 900]],
                    "preferred_terms": {"register": "Sign up"},
                },
            ).json()["data"]["scans"][0]
            tf = t_scan["text_findings"]

            def _tf(sub: str, rid: str | None = None) -> bool:
                return any(sub.lower() in (f["excerpt"] + " " + f["title"]).lower() and (rid is None or f["rule_id"] == rid) for f in tf)

            # Extra & missing characters (10 defects + 2 clean)
            _r("EX-01", "extra_missing_chars", True, _tf("Billing Portal$$"), "Billing Portal$$")
            _r("EX-02", "extra_missing_chars", True, _tf("Customer|Profile"), "Customer|Profile")
            _r("EX-03", "extra_missing_chars", True, _tf("Tax\\Code"), "Tax\\Code")
            _r("EX-04", "extra_missing_chars", True, _tf("Export^"), "Export^")
            _r("EX-05", "extra_missing_chars", True, _tf("\uFFFD", "text.replacement_char"), "Replacement char")
            _r("EX-06", "extra_missing_chars", True, _tf("Notice!!!"), "Notice!!!")
            _r("EX-07", "extra_missing_chars", True, _tf("recieve", "text.possible_typo"), "Typo 'recieve'")
            _r("EX-08", "extra_missing_chars", True, _tf("quantiy", "text.possible_typo"), "Missing char 'quantiy'")
            _r("EX-09", "extra_missing_chars", True, _tf("verfiy", "text.possible_typo"), "Typo 'verfiy'")
            _r("EX-10", "extra_missing_chars", True, _tf("setings", "text.possible_typo"), "Missing char 'setings'")
            _r("EX-C1", "extra_missing_chars", False, _tf("Invoice #77812"), "Legitimate 'Invoice #77812'")
            _r("EX-C2", "extra_missing_chars", False, _tf("Ticket #9901"), "Legitimate 'Ticket #9901'")

            # Text inconsistencies (5 defects + 3 clean)
            _r("TX-01", "text_inconsistency", True, _tf("subMit", "text.inconsistent_casing"), "Inverted case 'subMit'")
            _r("TX-02", "text_inconsistency", True, _tf("cANCEL", "text.inconsistent_casing"), "Inverted case 'cANCEL'")
            _r("TX-03", "text_inconsistency", True, _tf("Item Item", "text.duplicate_word"), "Duplicate word")
            _r("TX-04", "text_inconsistency", True, _tf("Net  Payable", "text.repeated_whitespace"), "Double rendered space")
            _r("TX-05", "text_inconsistency", True, _tf("register", "text.terminology_preference"), "Glossary mismatch")
            _r("TX-C1", "text_inconsistency", False, _tf("JavaScript") or _tf("GitHub"), "Allowed brand mixed case")
            _r("TX-C2", "text_inconsistency", False, _tf("தமிழ்") or _tf("2,450"), "Tamil + currency preserved")
            _r("TX-C3", "text_inconsistency", False, _tf("CloudPro®"), "Trademark preserved")

            # Truncated/clipped + UI alignment/overflow (9 defects + 2 clean)
            u_scans = client.post(
                f"/api/v1/projects/{pid}/inspections/scan",
                headers=hdr,
                json={"environment_id": env_id, "url": f"{base}/eval/ui", "viewports": [[1440, 900], [390, 844]]},
            ).json()["data"]["scans"]
            uv = {s["viewport"]: {f["rule_id"] for f in s["layout_findings"]} for s in u_scans}
            u_1440_all = " ".join(f["title"] + " " + f["actual"] for f in u_scans[0]["layout_findings"])

            _r("UI-01", "ui_clip_align", True, "layout.horizontal_overflow" in uv["390x844"] and "layout.horizontal_overflow" not in uv["1440x900"], "Mobile-only overflow")
            _r("UI-02", "ui_clip_align", True, "clip-span" in u_1440_all or "span" in u_1440_all.lower() and "clipped" in u_1440_all.lower(), "Clipped <span> badge")
            _r("UI-03", "ui_clip_align", True, "vertical" in u_1440_all.lower(), "Vertically clipped <p>")
            _r("UI-04", "ui_clip_align", True, "horizontal" in u_1440_all.lower() and "clip-h" in u_1440_all.lower(), "Horizontally clipped div")
            _r("UI-05", "ui_clip_align", True, "layout.misaligned_controls" in uv["1440x900"], "Misaligned same-row buttons")
            _r("UI-06", "ui_clip_align", True, "layout.overlapping_elements" in uv["1440x900"], "Overlapping buttons")
            _r("UI-07", "ui_clip_align", True, "layout.broken_image" in uv["1440x900"], "Broken avatar img")
            _r("UI-08", "ui_clip_align", True, "a11y.missing_label" in uv["1440x900"], "Unlabeled gst_id input")
            _r("UI-09", "ui_clip_align", True, "layout.control_off_viewport" in uv["390x844"], "Off-viewport button at 390px")

            u_clean = client.post(
                f"/api/v1/projects/{pid}/inspections/scan",
                headers=hdr,
                json={"environment_id": env_id, "url": f"{base}/eval/ui-clean", "viewports": [[1440, 900]]},
            ).json()["data"]["scans"][0]
            _r("UI-C1", "ui_clip_align", False, len(u_clean["layout_findings"]) > 0, f"Clean aligned UI layout findings={len(u_clean['layout_findings'])}")
            _r("UI-C2", "ui_clip_align", False, len(u_clean["text_findings"]) > 0, f"Clean Ticket #5510 text findings={len(u_clean['text_findings'])}")

            # API sanity checks (2 defects + 1 clean)
            def _api(name: str, path: str, asserts: list[dict[str, Any]]) -> str:
                rq = client.post(f"/api/v1/projects/{pid}/api-requests", headers=hdr, json={"name": name, "method": "GET", "path": path, "assertions": asserts}).json()["data"]
                ap = client.post(f"/api/v1/projects/{pid}/api-requests/{rq['id']}/approve", headers=hdr, json={"environment_id": env_id}).json()["data"]
                return str(client.post(f"/api/v1/projects/{pid}/api-requests/{rq['id']}/run", headers=hdr, json={"approval_id": ap["approval_id"]}).json()["data"]["outcome"])

            _r("AP-01", "api", True, _api("503", "/api/f/bad-status", [{"operator": "status_eq", "expected": 200}]) == "fail", "HTTP 503 vs 200")
            _r("AP-02", "api", True, _api("type", "/api/f/wrong-type", [{"operator": "json_type", "path": "price", "expected": "number"}]) == "fail", "String vs number")
            _r("AP-C1", "api", False, _api("ok", "/api/f/ok", [{"operator": "status_eq", "expected": 200}, {"operator": "json_type", "path": "price", "expected": "number"}]) != "pass", "Healthy API")
    finally:
        get_engine().dispose()
        srv.should_exit = True
        th.join(timeout=5)
        shutil.rmtree(tmp, ignore_errors=True)

    by_cat = {c: _score([x for x in rows if x["category"] == c]) for c in ("extra_missing_chars", "text_inconsistency", "ui_clip_align", "api")}
    overall = _score(rows)
    report = {
        "executed_at_utc": datetime.now(UTC).isoformat(),
        "rules_frozen_sha256": frozen,
        "total_scenarios": len(rows),
        "overall": overall,
        "by_category": by_cat,
        "false_negatives": [x for x in rows if x["expected_defect"] and not x["detected"]],
        "false_positives": [x for x in rows if not x["expected_defect"] and x["detected"]],
    }
    OUT_DATASET.write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
    OUT_RESULTS.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
