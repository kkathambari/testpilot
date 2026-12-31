"""End-to-end acceptance tests for SRS v2.0 Phase 5 (AT5-01..AT5-05, AI disabled)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from alembic import command
from alembic.config import Config
from app.config import Settings
from app.db.models import Finding, Observation
from app.db.session import get_engine, get_session_factory, init_db
from app.main import create_app
from fastapi.testclient import TestClient


def test_phase5_routes_return_503_when_disabled(tmp_path: Path) -> None:
    data_dir = tmp_path / "p5_off"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "testpilot.db"
    settings = Settings(
        data_dir=data_dir,
        db_url=f"sqlite:///{db_path.as_posix()}",
        ai_provider="disabled",
        enable_reporting=False,
        app_token="p5-disabled-token-12345",
    )
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.resolved_db_url)
    command.upgrade(cfg, "head")
    init_db(settings)
    headers = {"Authorization": f"Bearer {settings.get_or_create_token()}"}
    try:
        with TestClient(create_app(settings)) as client:
            cap = client.get("/api/v1/reporting/capability", headers=headers).json()["data"]
            assert cap["enabled"] is False
            assert (
                client.get("/api/v1/projects/dummy/metrics/dashboard", headers=headers).status_code
                == 503
            )
    finally:
        get_engine().dispose()


def test_phase5_workspace_acceptance_at5_01_to_at5_05(tmp_path: Path) -> None:
    data_dir = tmp_path / "p5_data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "testpilot.db"
    settings = Settings(
        data_dir=data_dir,
        db_url=f"sqlite:///{db_path.as_posix()}",
        ai_provider="disabled",  # Fully offline without Ollama!
        enable_reporting=True,
        app_token="phase5-test-token-123456",
    )
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.resolved_db_url)
    command.upgrade(cfg, "head")
    init_db(settings)

    headers = {"Authorization": f"Bearer {settings.get_or_create_token()}"}
    try:
        with TestClient(create_app(settings)) as client:
            proj = client.post(
                "/api/v1/projects",
                headers=headers,
                json={"name": "Workspace QA", "key": "WSQA", "scope_acknowledged": True},
            ).json()["data"]
            pid = proj["id"]

            other_proj = client.post(
                "/api/v1/projects",
                headers=headers,
                json={"name": "Other WS", "key": "OTWS", "scope_acknowledged": True},
            ).json()["data"]
            other_pid = other_proj["id"]

            # Seed one UI candidate finding (expected=None) and one API assertion finding
            sf = get_session_factory()
            with sf() as db:
                obs_ui = Observation(
                    project_id=pid,
                    source="ui_scan",
                    route="/ui-showcase",
                    viewport="390x844",
                    check_key="ui_text_layout_scan",
                    observed_value_json={},
                )
                obs_api = Observation(
                    project_id=pid,
                    source="api",
                    route="GET /api/orders/sample",
                    viewport="",
                    check_key="API-001",
                    observed_value_json={},
                )
                db.add_all([obs_ui, obs_api])
                db.flush()
                f_ui = Finding(
                    project_id=pid,
                    display_id="FND-001",
                    observation_id=obs_ui.id,
                    rule_id="text.repeated_punctuation",
                    category="ui_text_candidate",
                    title="Repeated punctuation '@@' in Order Details@@",
                    actual="Visible text showed 'Order Details@@' at h1.",
                    expected=None,
                    expected_source=None,
                    status="NEW",
                    suspected_severity="Low",
                )
                f_api = Finding(
                    project_id=pid,
                    display_id="FND-002",
                    observation_id=obs_api.id,
                    rule_id="api.assertion_failed",
                    category="assertion_failure",
                    title="API-001: Missing field 'id'",
                    actual="Path 'id' missing in HTTP 200 response.",
                    expected="Field 'id' must exist",
                    expected_source="approved_api_contract",
                    status="CONFIRMED",
                    suspected_severity="High",
                )
                db.add_all([f_ui, f_api])
                db.commit()
                f_ui_id, f_api_id = f_ui.id, f_api.id

            # AT5-01: Unified findings inbox is project-isolated & converts to draft bugs
            inbox = client.get(f"/api/v1/projects/{pid}/findings/inbox", headers=headers).json()[
                "data"
            ]
            assert len(inbox) == 2
            assert (
                client.get(f"/api/v1/projects/{other_pid}/findings/inbox", headers=headers).json()[
                    "data"
                ]
                == []
            )

            bug_ui = client.post(
                f"/api/v1/projects/{pid}/findings/{f_ui_id}/bug-draft",
                headers=headers,
                json={},
            )
            assert bug_ui.status_code == 201
            b_ui = bug_ui.json()["data"]
            assert "Needs clarification" in b_ui["expected"]  # never invents expected!
            assert b_ui["suspected_cause"] == ""  # never claims unverified cause!
            assert b_ui["status"] == "Draft"

            bug_api = client.post(
                f"/api/v1/projects/{pid}/findings/{f_api_id}/bug-draft",
                headers=headers,
                json={"severity": "High", "priority": "P1"},
            ).json()["data"]
            assert "Field 'id' must exist" in bug_api["expected"]
            assert "approved_api_contract" in bug_api["expected"]

            # AT5-04: Opposite-polarity bug is NOT flagged as duplicate
            b_pos = client.post(
                f"/api/v1/projects/{pid}/bugs",
                headers=headers,
                json={
                    "title": "Valid email accepted on login",
                    "expected": "Accept valid email",
                    "actual": "Accepted",
                },
            ).json()["data"]
            b_neg = client.post(
                f"/api/v1/projects/{pid}/bugs",
                headers=headers,
                json={
                    "title": "Invalid email accepted on login",
                    "expected": "Reject invalid email",
                    "actual": "Accepted",
                },
            ).json()["data"]
            sim = client.get(
                f"/api/v1/projects/{pid}/bugs/{b_pos['id']}/similar", headers=headers
            ).json()["data"]
            assert all(s["bug_id"] != b_neg["id"] for s in sim)

            # AT5-03: 5 planned cases (2 pass, 1 fail, 1 blocked, 1 not_run) -> 66.7% pass, 80.0% completion!
            case_ids = []
            for idx in range(5):
                c = client.post(
                    f"/api/v1/projects/{pid}/cases",
                    headers=headers,
                    json={
                        "title": f"Checkout check {idx + 1}",
                        "type": "positive",
                        "priority": "P2",
                        "steps": [{"action": "Open page", "expected": "Page loads"}],
                    },
                ).json()["data"]
                case_ids.append(c["id"])

            suite = client.post(
                f"/api/v1/projects/{pid}/suites",
                headers=headers,
                json={"name": "Smoke Suite", "case_ids": case_ids},
            )
            assert suite.status_code == 201
            assert (
                len(client.get(f"/api/v1/projects/{pid}/suites", headers=headers).json()["data"])
                == 1
            )

            run = client.post(
                f"/api/v1/projects/{pid}/runs",
                headers=headers,
                json={"name": "Build 1.0 Run", "case_ids": case_ids},
            ).json()["data"]
            rc_ids = [rc["id"] for rc in run["cases"]]

            # Fail requires actual_result; Blocked requires reason
            assert (
                client.post(
                    f"/api/v1/projects/{pid}/runs/{run['id']}/cases/{rc_ids[2]}/record",
                    headers=headers,
                    json={"status": "fail", "actual_result": ""},
                ).status_code
                == 422
            )
            assert (
                client.post(
                    f"/api/v1/projects/{pid}/runs/{run['id']}/cases/{rc_ids[3]}/record",
                    headers=headers,
                    json={"status": "blocked", "reason": ""},
                ).status_code
                == 422
            )

            client.post(
                f"/api/v1/projects/{pid}/runs/{run['id']}/cases/{rc_ids[0]}/record",
                headers=headers,
                json={"status": "pass"},
            )
            client.post(
                f"/api/v1/projects/{pid}/runs/{run['id']}/cases/{rc_ids[1]}/record",
                headers=headers,
                json={"status": "pass"},
            )
            client.post(
                f"/api/v1/projects/{pid}/runs/{run['id']}/cases/{rc_ids[2]}/record",
                headers=headers,
                json={"status": "fail", "actual_result": "Button misaligned"},
            )
            client.post(
                f"/api/v1/projects/{pid}/runs/{run['id']}/cases/{rc_ids[3]}/record",
                headers=headers,
                json={"status": "blocked", "reason": "Env down"},
            )
            # rc_ids[4] left not_run -> cannot complete yet
            assert (
                client.post(
                    f"/api/v1/projects/{pid}/runs/{run['id']}/complete", headers=headers
                ).status_code
                == 409
            )

            dash = client.get(f"/api/v1/projects/{pid}/metrics/dashboard", headers=headers).json()[
                "data"
            ]
            assert dash["execution"]["planned"] == 5
            assert dash["execution"]["pass_rate_pct"] == 66.7
            assert dash["execution"]["completion_pct"] == 80.0
            assert dash["findings"]["total"] == 2  # separate from pass/fail!
            assert dash["coverage"]["design_display"] == "N/A"  # zero denominator -> N/A

            # AT5-04: Retry creates attempt_no=2 without overwriting attempt 1; complete run
            ret = client.post(
                f"/api/v1/projects/{pid}/runs/{run['id']}/cases/{rc_ids[2]}/retry",
                headers=headers,
            ).json()["data"]
            assert ret["attempt_no"] == 2
            client.post(
                f"/api/v1/projects/{pid}/runs/{run['id']}/cases/{ret['id']}/record",
                headers=headers,
                json={"status": "pass"},
            )
            client.post(
                f"/api/v1/projects/{pid}/runs/{run['id']}/cases/{rc_ids[4]}/record",
                headers=headers,
                json={"status": "pass"},
            )
            comp = client.post(
                f"/api/v1/projects/{pid}/runs/{run['id']}/complete", headers=headers
            ).json()["data"]
            assert comp["state"] == "completed"
            assert comp["metrics"]["completion_pct"] == 100.0
            assert comp["metrics"]["pass_rate_pct"] == 100.0  # latest attempt passed!

            # AT5-02 & AT5-05: Daily report accurate + formula-injection escaped CSV
            today_str = date.today().isoformat()
            rep = client.post(
                f"/api/v1/projects/{pid}/reports/summary",
                headers=headers,
                json={
                    "start_date": today_str,
                    "end_date": today_str,
                    "timezone": "Asia/Kolkata",
                    "tester_notes": "=CMD|' /C calc'!A0",
                },
            ).json()["data"]
            assert "QA Report" in rep["markdown"]
            assert rep["findings_count"] == 2

            csv_res = client.post(
                f"/api/v1/projects/{pid}/reports/export-csv",
                headers=headers,
                json={
                    "start_date": today_str,
                    "end_date": today_str,
                    "timezone": "Asia/Kolkata",
                    "tester_notes": "=CMD|' /C calc'!A0",
                },
            )
            assert csv_res.status_code == 200
            assert "'=CMD" in csv_res.text  # formula-injection escaped!

            # AT5-05: Online backup & staged integrity verification (never touches live DB)
            bak = client.post("/api/v1/backups/create", headers=headers)
            assert bak.status_code == 201
            bak_path = bak.json()["data"]["backup_path"]
            staged = tmp_path / "staged_restore"
            ver = client.post(
                "/api/v1/backups/verify",
                headers=headers,
                json={"backup_path": bak_path, "staged_dir": str(staged)},
            ).json()["data"]
            assert ver["verified"] is True
            assert ver["integrity_check"] == "ok"
    finally:
        get_engine().dispose()
