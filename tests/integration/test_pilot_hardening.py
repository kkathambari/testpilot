"""Integration tests for enriched finding evidence, explicit review statuses & pilot dashboard."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from app.config import Settings
from app.db.models import Finding
from app.db.session import get_engine, get_session_factory, init_db
from app.main import create_app
from fastapi.testclient import TestClient


def test_finding_evidence_statuses_health_memory_and_pilot_dashboard(tmp_path: Path) -> None:
    data_dir = tmp_path / "hard_data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "testpilot.db"
    settings = Settings(
        _env_file=None,
        data_dir=data_dir,
        db_url=f"sqlite:///{db_path.as_posix()}",
        ai_provider="disabled",
        enable_browser=True,
        enable_reporting=True,
        app_token="hardening-token-12345678",
    )
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.resolved_db_url)
    command.upgrade(cfg, "head")
    init_db(settings)
    hdr = {"Authorization": f"Bearer {settings.get_or_create_token()}"}

    try:
        with TestClient(create_app(settings)) as client:
            # 1) /health exposes Python, Chromium, host memory telemetry & safeguard thresholds
            health = client.get("/api/v1/health", headers=hdr).json()["data"]
            assert health["ollama"]["provider"] == "disabled"
            mem = health["memory"]
            assert "python_rss_mb" in mem
            assert "chromium_rss_mb" in mem
            assert "total_gb" in mem
            assert mem["thresholds"] == {"warn_pct": 85, "suspend_pct": 90, "shutdown_pct": 95}

            pid = client.post(
                "/api/v1/projects",
                headers=hdr,
                json={"name": "Pilot Hardening", "key": "PHARD", "scope_acknowledged": True},
            ).json()["data"]["id"]

            # 2) Seed findings and verify explicit review statuses + rich evidence fields
            sf = get_session_factory()
            with sf() as db:
                f1 = Finding(
                    project_id=pid,
                    display_id="FND-001",
                    rule_id="text.stray_symbol",
                    category="ui_text_candidate",
                    title="Embedded stray symbol in 'Account|Menu'",
                    actual="Word boundary interrupted by '|'.",
                    expected="Clean label without stray delimiter",
                    expected_source="deterministic_rule",
                    rationale="Unexpected delimiter character embedded inside visible label text.",
                    element_selector="button#acct-btn",
                    repro_steps_json=["Open '/profile'.", "Locate 'button#acct-btn'."],
                    confidence_label="candidate",
                    status="NEW",
                )
                f2 = Finding(
                    project_id=pid,
                    display_id="FND-002",
                    rule_id="text.stray_symbol",
                    category="ui_text_candidate",
                    title="Intentional symbol",
                    actual="Observed intentionally.",
                    status="NEW",
                )
                db.add_all([f1, f2])
                db.commit()
                f1_id, f2_id = f1.id, f2.id

            listed = client.get(f"/api/v1/projects/{pid}/findings", headers=hdr).json()["data"]
            row1 = next(x for x in listed if x["id"] == f1_id)
            assert row1["element_selector"] == "button#acct-btn"
            assert "Unexpected delimiter" in row1["rationale"]
            assert len(row1["repro_steps"]) == 2
            assert row1["expected"] == "Clean label without stray delimiter"
            assert row1["confidence_label"] == "candidate"

            # Explicit review statuses: NEW -> CONFIRMED, FALSE_POSITIVE, NEEDS_CLARIFICATION
            assert (
                client.post(
                    f"/api/v1/projects/{pid}/findings/{f1_id}/review",
                    headers=hdr,
                    json={
                        "expected_version": 1,
                        "status": "CONFIRMED",
                        "review_note": "Verified on staging",
                    },
                ).json()["data"]["status"]
                == "CONFIRMED"
            )

            assert (
                client.post(
                    f"/api/v1/projects/{pid}/findings/{f2_id}/review",
                    headers=hdr,
                    json={
                        "expected_version": 1,
                        "status": "FALSE_POSITIVE",
                        "review_note": "Brand style",
                    },
                ).json()["data"]["status"]
                == "FALSE_POSITIVE"
            )

            # 3) Pilot Comparison Dashboard aggregates logged runs + live findings requiring review
            comp = client.post(
                f"/api/v1/projects/{pid}/pilot/comparisons",
                headers=hdr,
                json={
                    "module_name": "Orders Listing",
                    "manual_minutes": 60,
                    "assisted_minutes": 35,
                    "confirmed_defects": 4,
                    "false_positives": 1,
                    "defects_missed": 0,
                    "notes": "First supervised comparison",
                },
            )
            assert comp.status_code == 201

            dash = client.get(f"/api/v1/projects/{pid}/pilot/comparisons", headers=hdr).json()[
                "data"
            ]
            assert dash["sessions_count"] == 1
            assert dash["totals"]["manual_minutes"] == 60
            assert dash["totals"]["assisted_minutes"] == 35
            assert dash["totals"]["time_saved_minutes"] == 25
            assert dash["totals"]["time_saved_pct"] == 41.7
            assert dash["totals"]["confirmed_defects"] == 4
            assert dash["totals"]["false_positives"] == 1
            assert dash["totals"]["live_findings_confirmed"] == 1
            assert dash["totals"]["live_findings_false_positive"] == 1
            assert dash["totals"]["findings_requiring_review"] == 0
    finally:
        get_engine().dispose()
