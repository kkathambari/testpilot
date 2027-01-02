"""Real Playwright Chromium E2E acceptance tests for SRS v2.0 Phase 3 (AT3-01..AT3-05).

Runs against the local synthetic `demo/sample_qa_site` server with AI_PROVIDER=disabled.
No mocks, no external network targets.
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Generator
from pathlib import Path

import httpx
import pytest
import uvicorn
from alembic import command
from alembic.config import Config
from app.config import Settings
from app.db.session import get_engine, init_db
from app.main import create_app
from demo.sample_qa_site.app import create_fixture_app
from fastapi.testclient import TestClient


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def fixture_server_url() -> Generator[str, None, None]:
    port = _free_port()
    fx_app = create_fixture_app(default_mode="clean")
    config = uvicorn.Config(fx_app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}"
    for _ in range(40):
        try:
            if httpx.get(f"{url}/healthz", timeout=1, trust_env=False).status_code == 200:
                break
        except Exception:
            time.sleep(0.15)
    yield url
    server.should_exit = True
    thread.join(timeout=5)


def test_phase3_routes_return_503_when_capability_disabled(tmp_path: Path) -> None:
    data_dir = tmp_path / "p3_off"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "testpilot.db"
    settings = Settings(
        data_dir=data_dir,
        db_url=f"sqlite:///{db_path.as_posix()}",
        ai_provider="disabled",
        enable_ui_checks=False,
        app_token="p3-disabled-token-12345",
    )
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.resolved_db_url)
    command.upgrade(cfg, "head")
    init_db(settings)
    headers = {"Authorization": f"Bearer {settings.get_or_create_token()}"}
    try:
        with TestClient(create_app(settings)) as client:
            cap = client.get("/api/v1/inspections/capability", headers=headers).json()["data"]
            assert cap["enabled"] is False
            resp = client.get("/api/v1/projects/dummy/visual/baselines", headers=headers)
            assert resp.status_code == 503
    finally:
        get_engine().dispose()


@pytest.mark.integration
def test_phase3_real_playwright_acceptance_at3_01_to_at3_05(
    tmp_path: Path, fixture_server_url: str
) -> None:
    data_dir = tmp_path / "p3_data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "testpilot.db"
    settings = Settings(
        data_dir=data_dir,
        db_url=f"sqlite:///{db_path.as_posix()}",
        ai_provider="disabled",  # AT3-05: completely offline without AI!
        enable_browser=True,
        enable_ui_checks=True,
        memory_safeguards_enabled=False,
        app_token="phase3-test-token-123456",
    )
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.resolved_db_url)
    command.upgrade(cfg, "head")
    init_db(settings)

    headers = {"Authorization": f"Bearer {settings.get_or_create_token()}"}
    app = create_app(settings)
    try:
        with TestClient(app) as client:
            cap = client.get("/api/v1/inspections/capability", headers=headers).json()["data"]
            assert cap["enabled"] is True
            assert cap["playwright_installed"] is True

            proj = client.post(
                "/api/v1/projects",
                headers=headers,
                json={"name": "Sample Shop UI QA", "key": "UIQA", "scope_acknowledged": True},
            ).json()["data"]
            pid = proj["id"]

            other_proj = client.post(
                "/api/v1/projects",
                headers=headers,
                json={"name": "Other Project", "key": "OTHER", "scope_acknowledged": True},
            ).json()["data"]
            other_pid = other_proj["id"]

            env = client.post(
                f"/api/v1/projects/{pid}/environments",
                headers=headers,
                json={
                    "name": "Local Fixture",
                    "kind": "local",
                    "base_url": fixture_server_url,
                    "allow_mutations": False,
                    "authorization_note": "Synthetic localhost fixture",
                },
            ).json()["data"]

            # Out-of-scope URL denied before launching browser
            oos = client.post(
                f"/api/v1/projects/{pid}/inspections/scan",
                headers=headers,
                json={
                    "environment_id": env["id"],
                    "url": "https://example.invalid/outside",
                    "viewports": [[1440, 900]],
                },
            )
            assert oos.status_code in {400, 403}

            # AT3-01 & AT3-02: Flawed /ui-showcase across 1440x900 and 390x844
            scan_res = client.post(
                f"/api/v1/projects/{pid}/inspections/scan",
                headers=headers,
                json={
                    "environment_id": env["id"],
                    "url": f"{fixture_server_url}/ui-showcase?mode=flawed",
                    "viewports": [[1440, 900], [390, 844]],
                },
            )
            assert scan_res.status_code == 200
            sdata = scan_res.json()["data"]
            assert len(sdata["scans"]) == 2
            by_vp = {s["viewport"]: s for s in sdata["scans"]}

            # AT3-01: Text anomalies caught, Tamil/currency/TM preserved
            text_rules_1440 = {f["rule_id"] for f in by_vp["1440x900"]["text_findings"]}
            text_excerpts = " ".join(f["excerpt"] for f in by_vp["1440x900"]["text_findings"])
            assert "text.repeated_punctuation" in text_rules_1440
            assert "text.replacement_char" in text_rules_1440
            assert "text.duplicate_word" in text_rules_1440
            assert "வணக்கம்" not in text_excerpts
            assert "₹100" not in text_excerpts
            assert "SampleShop™" not in text_excerpts

            # AT3-02: Horizontal overflow at 390x844 ONLY (not 1440x900)
            layout_1440 = {f["rule_id"] for f in by_vp["1440x900"]["layout_findings"]}
            layout_390 = {f["rule_id"] for f in by_vp["390x844"]["layout_findings"]}
            assert "layout.horizontal_overflow" not in layout_1440
            assert "layout.horizontal_overflow" in layout_390
            assert "layout.broken_image" in layout_1440
            assert "layout.clipped_content" in layout_1440
            assert "a11y.missing_label" in layout_1440

            # Screenshot downloadable and cross-project isolated
            shot_key = by_vp["1440x900"]["screenshot_key"]
            assert (
                client.get(
                    f"/api/v1/projects/{pid}/evidence/{shot_key}", headers=headers
                ).status_code
                == 200
            )
            assert (
                client.get(
                    f"/api/v1/projects/{other_pid}/evidence/{shot_key}", headers=headers
                ).status_code
                == 404
            )

            # P3-10: Repeated scan deduplicates findings by fingerprint
            rescan = client.post(
                f"/api/v1/projects/{pid}/inspections/scan",
                headers=headers,
                json={
                    "environment_id": env["id"],
                    "url": f"{fixture_server_url}/ui-showcase?mode=flawed",
                    "viewports": [[1440, 900]],
                },
            ).json()["data"]
            assert rescan["total_findings_created"] == 0
            assert rescan["total_findings_deduplicated"] > 0

            # AT3-01 (clean mode): zero text/layout findings on clean page
            clean_scan = client.post(
                f"/api/v1/projects/{pid}/inspections/scan",
                headers=headers,
                json={
                    "environment_id": env["id"],
                    "url": f"{fixture_server_url}/ui-showcase?mode=clean",
                    "viewports": [[1440, 900]],
                },
            ).json()["data"]
            clean_1440 = clean_scan["scans"][0]
            assert clean_1440["text_findings"] == []
            assert clean_1440["layout_findings"] == []

            # AT3-03: Visual baseline approve & diff (match, diff_detected, incomparable)
            bl = client.post(
                f"/api/v1/projects/{pid}/visual/baselines",
                headers=headers,
                json={
                    "observation_id": clean_1440["observation_id"],
                    "build_label": "clean-v1",
                    "tolerance_percent": 0.5,
                },
            )
            assert bl.status_code == 201
            bl_id = bl.json()["data"]["id"]

            # Same image -> match
            diff_same = client.post(
                f"/api/v1/projects/{pid}/visual/diffs",
                headers=headers,
                json={
                    "baseline_id": bl_id,
                    "current_observation_id": clean_1440["observation_id"],
                },
            ).json()["data"]
            assert diff_same["status"] == "match"

            # Different height / page (flawed 1440 vs clean 1440) -> diff_detected or incomparable
            diff_flawed = client.post(
                f"/api/v1/projects/{pid}/visual/diffs",
                headers=headers,
                json={
                    "baseline_id": bl_id,
                    "current_observation_id": by_vp["1440x900"]["observation_id"],
                },
            ).json()["data"]
            assert diff_flawed["status"] in {"diff_detected", "incomparable"}

            # Mismatched viewport (390 vs 1440) -> strictly incomparable
            diff_inc = client.post(
                f"/api/v1/projects/{pid}/visual/diffs",
                headers=headers,
                json={
                    "baseline_id": bl_id,
                    "current_observation_id": by_vp["390x844"]["observation_id"],
                },
            ).json()["data"]
            assert diff_inc["status"] == "incomparable"
            assert diff_inc["comparable"] is False

            # AT3-04: Non-submitting field validation matrix on /orders/create
            matrix_preview = client.post(
                f"/api/v1/projects/{pid}/fields/matrix",
                headers=headers,
                json={
                    "field_name": "quantity",
                    "input_type": "number",
                    "min_num": 1,
                    "max_num": 99,
                },
            ).json()["data"]["cases"]
            assert any(c["value"] == "100" for c in matrix_preview)

            # allow_submit=True blocked (P3-08)
            blocked_sub = client.post(
                f"/api/v1/projects/{pid}/fields/run",
                headers=headers,
                json={
                    "environment_id": env["id"],
                    "url": f"{fixture_server_url}/orders/create",
                    "field_selector": "#customer_name",
                    "field_name": "customer_name",
                    "required": True,
                    "allow_submit": True,
                },
            )
            assert blocked_sub.status_code == 400
            assert blocked_sub.json()["error"]["code"] == "submit_not_allowed"

            # Live non-submitting run on required #customer_name (clean mode)
            run_cust = client.post(
                f"/api/v1/projects/{pid}/fields/run",
                headers=headers,
                json={
                    "environment_id": env["id"],
                    "url": f"{fixture_server_url}/orders/create?mode=clean",
                    "field_selector": "#customer_name",
                    "field_name": "customer_name",
                    "input_type": "text",
                    "required": True,
                    "max_length": 100,
                    "allow_submit": False,
                },
            ).json()["data"]
            assert run_cust["submitted"] is False
            assert run_cust["counts"]["pass"] >= 1
            assert run_cust["counts"]["candidate"] >= 2  # Tamil + symbol

            # Live non-submitting run on numeric #quantity
            run_qty = client.post(
                f"/api/v1/projects/{pid}/fields/run",
                headers=headers,
                json={
                    "environment_id": env["id"],
                    "url": f"{fixture_server_url}/orders/create?mode=clean",
                    "field_selector": "#quantity",
                    "field_name": "quantity",
                    "input_type": "number",
                    "min_num": 1,
                    "max_num": 99,
                    "allow_submit": False,
                },
            ).json()["data"]
            assert run_qty["submitted"] is False
            assert run_qty["counts"]["pass"] >= 4

            # AT3-05: Findings are NEW (never auto-confirmed), and rule exception suppresses
            exc_rec = client.post(
                f"/api/v1/projects/{pid}/inspections/exceptions",
                headers=headers,
                json={
                    "rule_id": "text.repeated_punctuation",
                    "pattern": "Submit!!",
                    "reason": "Intentional test exception",
                },
            )
            assert exc_rec.status_code == 201
            exc_id = exc_rec.json()["data"]["id"]
            assert (
                len(
                    client.get(
                        f"/api/v1/projects/{pid}/inspections/exceptions", headers=headers
                    ).json()["data"]
                )
                == 1
            )

            suppressed_scan = client.post(
                f"/api/v1/projects/{pid}/inspections/scan",
                headers=headers,
                json={
                    "environment_id": env["id"],
                    "url": f"{fixture_server_url}/ui-showcase?mode=flawed",
                    "viewports": [[1440, 900]],
                },
            ).json()["data"]["scans"][0]
            assert not any("Submit!!" in f["excerpt"] for f in suppressed_scan["text_findings"])

            # Cross-project exception deletion denied (404)
            assert (
                client.delete(
                    f"/api/v1/projects/{other_pid}/inspections/exceptions/{exc_id}", headers=headers
                ).status_code
                == 404
            )
            assert (
                client.delete(
                    f"/api/v1/projects/{pid}/inspections/exceptions/{exc_id}", headers=headers
                ).status_code
                == 204
            )

            # All generated findings remain status='NEW' until human review
            all_findings = client.get(f"/api/v1/projects/{pid}/findings", headers=headers).json()[
                "data"
            ]
            assert len(all_findings) > 0
            assert all(f["status"] == "NEW" for f in all_findings)
    finally:
        get_engine().dispose()
