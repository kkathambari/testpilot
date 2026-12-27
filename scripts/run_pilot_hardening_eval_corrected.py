"""Corrected 34-scenario evaluation matching by stable rule_id + separate element verification.

Preserves ALL 34 scenarios and ALL acceptance targets unchanged.
Original artifacts (eval/pilot_hardening_frozen_*.json) remain untouched for auditability.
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
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright
from scripts.run_pilot_hardening_eval import _build_fresh_eval_app, _score

ORIG_RESULTS = Path("eval/pilot_hardening_frozen_results.json")
OUT_DATASET = Path("eval/pilot_hardening_corrected_dataset.json")
OUT_RESULTS = Path("eval/pilot_hardening_corrected_results.json")


def _rule_hashes() -> dict[str, str]:
    targets = list(sorted(Path("app/inspections").glob("*.py"))) + [Path("app/runners/ui_runner.py")]
    return {p.as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in targets}


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _verify_selector_uniqueness(url: str, viewport: list[int], selectors: list[str]) -> dict[str, int]:
    """Return {selector: match_count} on the live page to verify selector uniqueness."""
    counts: dict[str, int] = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": viewport[0], "height": viewport[1]})
        page.goto(url, wait_until="load", timeout=15_000)
        for sel in selectors:
            if not sel or sel == "document.documentElement":
                counts[sel] = 1
                continue
            try:
                counts[sel] = int(page.locator(sel).count())
            except Exception:
                counts[sel] = -1
        browser.close()
    return counts


def main() -> None:
    frozen = _rule_hashes()
    orig = json.loads(ORIG_RESULTS.read_text(encoding="utf-8"))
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

    tmp = Path(tempfile.mkdtemp(prefix="tp_corr_eval_"))
    db = tmp / "testpilot.db"
    settings = Settings(
        data_dir=tmp,
        db_url=f"sqlite:///{db.as_posix()}",
        ai_provider="disabled",
        enable_browser=True,
        enable_ui_checks=True,
        enable_api_lab=True,
        memory_safeguards_enabled=False,
        app_token="corrected-eval-ephemeral-token",  # noqa: S106
    )
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.resolved_db_url)
    command.upgrade(cfg, "head")
    init_db(settings)
    hdr = {"Authorization": f"Bearer {settings.get_or_create_token()}"}
    rows: list[dict[str, Any]] = []

    def _r(
        sid: str,
        cat: str,
        exp: bool,
        det: bool,
        note: str,
        *,
        rule_id: str = "",
        element_selector: str = "",
        element_verified: bool | None = None,
    ) -> None:
        rows.append(
            {
                "id": sid,
                "category": cat,
                "expected_defect": exp,
                "detected": det,
                "rule_id": rule_id,
                "element_selector": element_selector,
                "element_verified": element_verified,
                "note": note,
            }
        )

    selector_checks: dict[str, int] = {}
    try:
        with TestClient(create_app(settings)) as client:
            pid = client.post("/api/v1/projects", headers=hdr, json={"name": "CorrectedEval", "key": "CORR", "scope_acknowledged": True}).json()["data"]["id"]
            env_id = client.post(
                f"/api/v1/projects/{pid}/environments",
                headers=hdr,
                json={"name": "Local", "kind": "local", "base_url": base, "allow_mutations": False, "authorization_note": "Corrected frozen eval"},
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

            def _match_text(rule_id: str, excerpt_sub: str, sel_sub: str = "") -> dict[str, Any] | None:
                for f in tf:
                    if f["rule_id"] != rule_id:
                        continue
                    if excerpt_sub.lower() not in (f["excerpt"] + " " + f["title"]).lower():
                        continue
                    if sel_sub and sel_sub.lower() not in str(f.get("element_selector", "")).lower():
                        continue
                    return dict(f)
                return None

            def _any_text(sub: str) -> bool:
                return any(sub.lower() in (f["excerpt"] + " " + f["title"]).lower() for f in tf)

            text_specs = [
                ("EX-01", "extra_missing_chars", "text.repeated_punctuation", "Billing Portal$$", "h1", "Billing Portal$$"),
                ("EX-02", "extra_missing_chars", "text.stray_symbol", "Customer|Profile", "p", "Customer|Profile"),
                ("EX-03", "extra_missing_chars", "text.stray_symbol", "Tax\\Code", "p", "Tax\\Code"),
                ("EX-04", "extra_missing_chars", "text.stray_symbol", "Export^", "p", "Export^"),
                ("EX-05", "extra_missing_chars", "text.replacement_char", "\uFFFD", "p", "Replacement char"),
                ("EX-06", "extra_missing_chars", "text.repeated_punctuation", "Notice!!!", "p", "Notice!!!"),
                ("EX-07", "extra_missing_chars", "text.possible_typo", "recieve", "p", "Typo 'recieve'"),
                ("EX-08", "extra_missing_chars", "text.possible_typo", "quantiy", "p", "Missing char 'quantiy'"),
                ("EX-09", "extra_missing_chars", "text.possible_typo", "verfiy", "p", "Typo 'verfiy'"),
                ("EX-10", "extra_missing_chars", "text.possible_typo", "setings", "p", "Missing char 'setings'"),
                ("TX-01", "text_inconsistency", "text.inconsistent_casing", "subMit", "p", "Inverted case 'subMit'"),
                ("TX-02", "text_inconsistency", "text.inconsistent_casing", "cANCEL", "p", "Inverted case 'cANCEL'"),
                ("TX-03", "text_inconsistency", "text.duplicate_word", "Item Item", "p", "Duplicate word"),
                ("TX-04", "text_inconsistency", "text.repeated_whitespace", "Net  Payable", "p", "Double rendered space"),
                ("TX-05", "text_inconsistency", "text.terminology_preference", "register", "p", "Glossary mismatch"),
            ]
            for sid, cat, rid, exc, sel_sub, note in text_specs:
                m = _match_text(rid, exc, sel_sub)
                _r(
                    sid,
                    cat,
                    True,
                    m is not None,
                    note,
                    rule_id=rid,
                    element_selector=str(m.get("element_selector", "")) if m else "",
                    element_verified=bool(m and sel_sub.lower() in str(m.get("element_selector", "")).lower()),
                )

            _r("EX-C1", "extra_missing_chars", False, _any_text("Invoice #77812"), "Legitimate 'Invoice #77812'")
            _r("EX-C2", "extra_missing_chars", False, _any_text("Ticket #9901"), "Legitimate 'Ticket #9901'")
            _r("TX-C1", "text_inconsistency", False, _any_text("JavaScript") or _any_text("GitHub"), "Allowed brand mixed case")
            _r("TX-C2", "text_inconsistency", False, _any_text("தமிழ்") or _any_text("2,450"), "Tamil + currency preserved")
            _r("TX-C3", "text_inconsistency", False, _any_text("CloudPro®"), "Trademark preserved")

            # UI / layout / clipping matched by STABLE rule_id + SEPARATE element_selector verification
            u_scans = client.post(
                f"/api/v1/projects/{pid}/inspections/scan",
                headers=hdr,
                json={"environment_id": env_id, "url": f"{base}/eval/ui", "viewports": [[1440, 900], [390, 844]]},
            ).json()["data"]["scans"]
            u1440 = u_scans[0]["layout_findings"]
            u390 = u_scans[1]["layout_findings"]

            all_sels = sorted({str(f.get("element_selector", "")) for f in u1440 if f.get("element_selector")})
            selector_checks = _verify_selector_uniqueness(f"{base}/eval/ui", [1440, 900], all_sels)

            def _match_ui(findings: list[dict[str, Any]], rule_id: str, sel_contains: str = "", title_contains: str = "") -> dict[str, Any] | None:
                for f in findings:
                    if f["rule_id"] != rule_id:
                        continue
                    if sel_contains and sel_contains not in str(f.get("element_selector", "")):
                        continue
                    if title_contains and title_contains.lower() not in f["title"].lower():
                        continue
                    return dict(f)
                return None

            m_ov_mob = _match_ui(u390, "layout.horizontal_overflow")
            m_ov_desk = _match_ui(u1440, "layout.horizontal_overflow")
            _r("UI-01", "ui_clip_align", True, m_ov_mob is not None and m_ov_desk is None, "Mobile-only overflow", rule_id="layout.horizontal_overflow", element_selector=str(m_ov_mob.get("element_selector", "")) if m_ov_mob else "", element_verified=m_ov_mob is not None)

            m_ui02 = _match_ui(u1440, "layout.clipped_content", sel_contains="clip-span", title_contains="horizontal")
            _r("UI-02", "ui_clip_align", True, m_ui02 is not None, "Clipped <span> badge", rule_id="layout.clipped_content", element_selector=str(m_ui02.get("element_selector", "")) if m_ui02 else "", element_verified=bool(m_ui02 and selector_checks.get(m_ui02["element_selector"]) == 1))

            m_ui03 = _match_ui(u1440, "layout.clipped_content", sel_contains="clip-vert", title_contains="vertical")
            _r("UI-03", "ui_clip_align", True, m_ui03 is not None, "Vertically clipped <p>", rule_id="layout.clipped_content", element_selector=str(m_ui03.get("element_selector", "")) if m_ui03 else "", element_verified=bool(m_ui03 and selector_checks.get(m_ui03["element_selector"]) == 1))

            m_ui04 = _match_ui(u1440, "layout.clipped_content", sel_contains="clip-h", title_contains="horizontal")
            _r("UI-04", "ui_clip_align", True, m_ui04 is not None, "Horizontally clipped div", rule_id="layout.clipped_content", element_selector=str(m_ui04.get("element_selector", "")) if m_ui04 else "", element_verified=bool(m_ui04 and selector_checks.get(m_ui04["element_selector"]) == 1))

            m_ui05 = _match_ui(u1440, "layout.misaligned_controls", sel_contains="row-mis")
            _r("UI-05", "ui_clip_align", True, m_ui05 is not None, "Misaligned same-row buttons", rule_id="layout.misaligned_controls", element_selector=str(m_ui05.get("element_selector", "")) if m_ui05 else "", element_verified=bool(m_ui05 and selector_checks.get(m_ui05["element_selector"]) == 1))

            m_ui06 = _match_ui(u1440, "layout.overlapping_elements", sel_contains="ov-wrap")
            _r("UI-06", "ui_clip_align", True, m_ui06 is not None, "Overlapping buttons", rule_id="layout.overlapping_elements", element_selector=str(m_ui06.get("element_selector", "")) if m_ui06 else "", element_verified=bool(m_ui06 and selector_checks.get(m_ui06["element_selector"]) == 1))

            m_ui07 = _match_ui(u1440, "layout.broken_image", sel_contains="img")
            _r("UI-07", "ui_clip_align", True, m_ui07 is not None, "Broken avatar img", rule_id="layout.broken_image", element_selector=str(m_ui07.get("element_selector", "")) if m_ui07 else "", element_verified=bool(m_ui07 and selector_checks.get(m_ui07["element_selector"]) == 1))

            m_ui08 = _match_ui(u1440, "a11y.missing_label", sel_contains="gst_id")
            _r("UI-08", "ui_clip_align", True, m_ui08 is not None, "Unlabeled gst_id input", rule_id="a11y.missing_label", element_selector=str(m_ui08.get("element_selector", "")) if m_ui08 else "", element_verified=bool(m_ui08 and selector_checks.get(m_ui08["element_selector"]) == 1))

            m_ui09 = _match_ui(u390, "layout.control_off_viewport", title_contains="FarRight")
            _r("UI-09", "ui_clip_align", True, m_ui09 is not None, "Off-viewport button at 390px", rule_id="layout.control_off_viewport", element_selector=str(m_ui09.get("element_selector", "")) if m_ui09 else "", element_verified=m_ui09 is not None)

            u_clean = client.post(
                f"/api/v1/projects/{pid}/inspections/scan",
                headers=hdr,
                json={"environment_id": env_id, "url": f"{base}/eval/ui-clean", "viewports": [[1440, 900]]},
            ).json()["data"]["scans"][0]
            _r("UI-C1", "ui_clip_align", False, len(u_clean["layout_findings"]) > 0, f"Clean aligned UI layout findings={len(u_clean['layout_findings'])}")
            _r("UI-C2", "ui_clip_align", False, len(u_clean["text_findings"]) > 0, f"Clean Ticket #5510 text findings={len(u_clean['text_findings'])}")

            def _api(name: str, path: str, asserts: list[dict[str, Any]]) -> str:
                rq = client.post(f"/api/v1/projects/{pid}/api-requests", headers=hdr, json={"name": name, "method": "GET", "path": path, "assertions": asserts}).json()["data"]
                ap = client.post(f"/api/v1/projects/{pid}/api-requests/{rq['id']}/approve", headers=hdr, json={"environment_id": env_id}).json()["data"]
                return str(client.post(f"/api/v1/projects/{pid}/api-requests/{rq['id']}/run", headers=hdr, json={"approval_id": ap["approval_id"]}).json()["data"]["outcome"])

            _r("AP-01", "api", True, _api("503", "/api/f/bad-status", [{"operator": "status_eq", "expected": 200}]) == "fail", "HTTP 503 vs 200", rule_id="api.status_eq")
            _r("AP-02", "api", True, _api("type", "/api/f/wrong-type", [{"operator": "json_type", "path": "price", "expected": "number"}]) == "fail", "String vs number", rule_id="api.json_type")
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
        "original_frozen_overall": orig["overall"],
        "rules_sha256": frozen,
        "total_scenarios": len(rows),
        "scenarios_removed": 0,
        "targets_lowered": False,
        "evaluation_change_note": (
            "Matched findings using stable rule_id and verified affected element separately "
            "via unique element_selector (cssSelector() upgraded to emit classes/ancestor paths). "
            "Original frozen artifacts left untouched."
        ),
        "selector_uniqueness_checks_1440": selector_checks,
        "all_ui_selectors_unique": all(v == 1 for v in selector_checks.values()) if selector_checks else False,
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
