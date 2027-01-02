"""End-to-end integration tests proving every previously standalone module is wired into real workflows."""

from __future__ import annotations

import io
import socket
import threading
import time
from collections.abc import Generator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from alembic import command
from alembic.config import Config
from app.ai.provider import MockProvider
from app.config import Settings
from app.db.models import Finding, Observation
from app.db.session import get_engine, get_session_factory, init_db
from app.domain.enums import AppError, JobState
from app.jobs.queue import enqueue_job, mark_job_failed
from app.jobs.worker import execute_job
from app.main import create_app
from fastapi.testclient import TestClient
from PIL import Image


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture()
def a11y_server() -> Generator[str, None, None]:
    port = _free_port()
    html = b"""<html><head><title>A11y Fixture</title></head><body>
      <h1>Main Title</h1>
      <h3>Skipped heading</h3>
      <img src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==" />
      <img src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==" alt="" />
      <button id="dup" class="icon-only"></button>
      <a id="dup" href="/ok">Accessible Link</a>
      <div role="notarole">Bad ARIA</div>
    </body></html>"""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, _fmt: str, *_args: Any) -> None:
            return

        def do_GET(self) -> None:  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    time.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.integration
def test_full_integrated_workflow_design_a11y_taxonomy_outcomes_retries_privacy(
    tmp_path: Path, a11y_server: str
) -> None:
    data_dir = tmp_path / "int_data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "testpilot.db"
    settings = Settings(
        _env_file=None,
        data_dir=data_dir,
        db_url=f"sqlite:///{db_path.as_posix()}",
        ai_provider="disabled",
        enable_browser=True,
        enable_ui_checks=True,
        enable_api_lab=True,
        enable_reporting=True,
        memory_safeguards_enabled=False,
        memory_profile="custom",
        memory_warn_pct=97,
        memory_suspend_pct=98,
        memory_shutdown_pct=100,
        app_token="integration-token-12345678",
    )
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.resolved_db_url)
    command.upgrade(cfg, "head")
    init_db(settings)
    hdr = {"Authorization": f"Bearer {settings.get_or_create_token()}"}

    try:
        with TestClient(create_app(settings)) as client:
            # 1) Create project & local authorized environment & requirement
            pid = client.post(
                "/api/v1/projects",
                headers=hdr,
                json={"name": "Integrated QA", "key": "INTQ", "scope_acknowledged": True},
            ).json()["data"]["id"]
            other_pid = client.post(
                "/api/v1/projects",
                headers=hdr,
                json={"name": "Other", "key": "OTHQ", "scope_acknowledged": True},
            ).json()["data"]["id"]
            env_id = client.post(
                f"/api/v1/projects/{pid}/environments",
                headers=hdr,
                json={
                    "name": "Local A11y",
                    "kind": "local",
                    "base_url": a11y_server,
                    "allow_mutations": False,
                    "authorization_note": "Synthetic local fixture",
                },
            ).json()["data"]["id"]
            req = client.post(
                f"/api/v1/projects/{pid}/requirements",
                headers=hdr,
                json={
                    "title": "Cart Qty",
                    "content": "As a shopper, quantity must be between 1 and 99. Order moves Draft -> Paid.",
                },
            ).json()["data"]

            # 2) Phase 2: Deterministic design preview + hybrid note + save drafts -> approve -> export
            gen = client.post(
                f"/api/v1/projects/{pid}/design/generate",
                headers=hdr,
                json={
                    "requirement_revision_ids": [req["current_revision_id"]],
                    "mode": "hybrid",
                    "max_cases_per_req": 8,
                    "decision_conditions": ["In stock", "Qty valid"],
                    "pairwise_dimensions": {"role": ["guest", "user"], "vp": ["desktop", "mobile"]},
                },
            )
            assert gen.status_code == 200, gen.text
            gd = gen.json()["data"]
            assert len(gd["preview_cases"]) >= 4
            assert len(gd["decision_tables"]) == 4
            assert len(gd["pairwise_matrix"]) == 4
            assert "AI_PROVIDER=disabled" in gd["ai_note"]

            first_pc = gd["preview_cases"][0]
            saved = client.post(
                f"/api/v1/projects/{pid}/design/save-drafts",
                headers=hdr,
                json={
                    "cases": [
                        {
                            "title": f"{first_pc['title']} (edited)",
                            "case_type": first_pc["type"],
                            "priority": "P1",
                            "preconditions": first_pc["preconditions"],
                            "steps": first_pc["steps"],
                            "expected_summary": first_pc["expected_summary"],
                            "requirement_revision_ids": [req["current_revision_id"]],
                            "test_technique": first_pc["test_technique"],
                            "provenance_source": "deterministic",
                            "confirm_duplicate": True,
                        }
                    ]
                },
            )
            assert saved.status_code == 201
            case_id = saved.json()["data"]["saved"][0]["id"]
            case_rec = client.get(f"/api/v1/projects/{pid}/cases/{case_id}", headers=hdr).json()[
                "data"
            ]
            assert case_rec["provenance"]["origin"] == "deterministic"
            appr = client.post(
                f"/api/v1/projects/{pid}/cases/{case_id}/approve",
                headers=hdr,
                json={"expected_version": case_rec["version"], "confirm_duplicate": True},
            )
            assert appr.status_code == 200

            # 3) Phase 3 & 4: Real UI scan runs accessibility rules + taxonomy separation
            scan = client.post(
                f"/api/v1/projects/{pid}/inspections/scan",
                headers=hdr,
                json={
                    "environment_id": env_id,
                    "url": f"{a11y_server}/",
                    "viewports": [[1440, 900]],
                },
            )
            assert scan.status_code == 200, scan.text
            sc = scan.json()["data"]["scans"][0]
            a11y_ids = {f["rule_id"] for f in sc["a11y_findings"]}
            assert "a11y.missing_lang" in a11y_ids
            assert "a11y.img_missing_alt" in a11y_ids
            assert "a11y.missing_accessible_name" in a11y_ids
            assert "a11y.heading_level_skip" in a11y_ids
            assert "a11y.duplicate_id" in a11y_ids
            assert "a11y.invalid_aria_role" in a11y_ids
            assert "do NOT guarantee full WCAG" in sc["a11y_disclaimer"]

            # Unified findings endpoint exposes taxonomy separation (defect_category, severity, confidence)
            unified = client.get(f"/api/v1/projects/{pid}/findings/inbox", headers=hdr).json()[
                "data"
            ]
            a11y_row = next(r for r in unified if r["rule_id"] == "a11y.img_missing_alt")
            assert a11y_row["defect_category"] == "accessibility_finding"
            assert a11y_row["status"] == "NEW"
            assert a11y_row["severity"] in {"Low", "Medium", "High", "Critical"}
            assert a11y_row["confidence"] == "observed"

            # Convert finding to bug preserves taxonomy provenance
            bug_conv = client.post(
                f"/api/v1/projects/{pid}/findings/{a11y_row['id']}/bug-draft",
                headers=hdr,
                json={},
            )
            assert bug_conv.status_code == 201, bug_conv.text
            assert (
                bug_conv.json()["data"]["provenance"]["defect_category"] == "accessibility_finding"
            )

            # 4) Phase 5: Standardized outcomes in workspace runs API
            suite = client.post(
                f"/api/v1/projects/{pid}/suites",
                headers=hdr,
                json={"name": "Smoke Suite", "case_ids": [case_id]},
            ).json()["data"]
            run = client.post(
                f"/api/v1/projects/{pid}/runs",
                headers=hdr,
                json={
                    "name": "Manual Run 1",
                    "suite_id": suite["id"],
                    "case_ids": [case_id],
                    "environment_id": env_id,
                    "mode": "manual",
                },
            ).json()["data"]
            runs_list = client.get(f"/api/v1/projects/{pid}/runs", headers=hdr).json()["data"]
            rc0 = next(r for r in runs_list if r["id"] == run["id"])["cases"][0]
            assert rc0["standardized_outcome"] == "SKIPPED"
            assert rc0["is_product_defect"] is False

            # 5) Phase 7: Evidence privacy warnings, manual mask, cross-project 404, secure delete
            ev_key = sc["screenshot_key"]
            assert (
                client.get(
                    f"/api/v1/projects/{other_pid}/evidence-privacy/{ev_key}", headers=hdr
                ).status_code
                == 404
            )
            priv = client.get(f"/api/v1/projects/{pid}/evidence-privacy/{ev_key}", headers=hdr)
            assert priv.status_code == 200
            assert priv.json()["data"]["warnings"]

            mask_res = client.post(
                f"/api/v1/projects/{pid}/evidence-mask/{ev_key}",
                headers=hdr,
                json={"regions": [[0, 0, 50, 50]], "color": "#000000"},
            )
            assert mask_res.status_code == 200
            masked_key = mask_res.json()["data"]["storage_key"]
            masked_bytes = client.get(
                f"/api/v1/projects/{pid}/evidence/{masked_key}", headers=hdr
            ).content
            img = Image.open(io.BytesIO(masked_bytes)).convert("RGB")
            assert img.getpixel((10, 10)) == (0, 0, 0)

            del_res = client.delete(f"/api/v1/projects/{pid}/evidence/{masked_key}", headers=hdr)
            assert del_res.status_code == 200
            assert del_res.json()["data"]["deleted"] is True
            assert "SSD" in del_res.json()["data"]["ssd_caveat"]

            # Confirm DB reference cleared
            sf = get_session_factory()
            with sf() as db:
                obs_left = db.get(Observation, sc["observation_id"])
                assert obs_left is not None and not obs_left.screenshot_key
                fnd_left = db.get(Finding, a11y_row["id"])
                assert fnd_left is not None and not fnd_left.evidence_key

            # 6) Phase 6: Bounded job retries (transient retried, permanent NOT retried)
            with sf() as db:
                jt = enqueue_job(db, project_id=pid, kind="analyze", input_ref={"source_ids": []})
                with patch(
                    "app.jobs.worker.run_analyze_task",
                    side_effect=AppError("Transient timeout", code="ollama_timeout"),
                ):
                    r1 = execute_job(db, jt, MockProvider())
                assert r1["requeued"] is True
                db.refresh(jt)
                assert jt.state == JobState.QUEUED.value
                assert jt.input_ref_json["_retry_count"] == 1

                # Permanent validation error is NEVER retried!
                jp = enqueue_job(db, project_id=pid, kind="analyze", input_ref={"source_ids": []})
                mark_job_failed(db, jp.id, "validation_error", "Bad config")
            retry_denied = client.post(
                f"/api/v1/jobs/{jp.id}/retry", headers=hdr, params={"project_id": pid}
            )
            assert retry_denied.status_code == 422
    finally:
        get_engine().dispose()
