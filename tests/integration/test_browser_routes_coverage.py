"""Focused integration tests covering browser_routes validation, CRUD, and error branches."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from app.config import Settings
from app.db.models import Observation
from app.db.session import get_engine, get_session_factory, init_db
from app.main import create_app
from fastapi.testclient import TestClient


@pytest.mark.integration
def test_browser_routes_disabled_gate_returns_503(tmp_path: Path) -> None:
    data_dir = tmp_path / "br_off"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "testpilot.db"
    settings = Settings(
        data_dir=data_dir,
        db_url=f"sqlite:///{db_path.as_posix()}",
        ai_provider="disabled",
        enable_browser=False,
        app_token="br-off-token-12345678",
    )
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.resolved_db_url)
    command.upgrade(cfg, "head")
    init_db(settings)
    hdr = {"Authorization": f"Bearer {settings.get_or_create_token()}"}
    try:
        with TestClient(create_app(settings)) as client:
            assert (
                client.get("/api/v1/browser/capability", headers=hdr).json()["data"]["enabled"]
                is False
            )
            assert (
                client.get("/api/v1/projects/p1/browser/sessions", headers=hdr).status_code == 503
            )
            assert client.get("/api/v1/projects/p1/workflows", headers=hdr).status_code == 503
    finally:
        get_engine().dispose()


@pytest.mark.integration
def test_browser_routes_workflows_observations_evidence_and_404s(tmp_path: Path) -> None:
    data_dir = tmp_path / "br_on"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "testpilot.db"
    settings = Settings(
        data_dir=data_dir,
        db_url=f"sqlite:///{db_path.as_posix()}",
        ai_provider="disabled",
        enable_browser=True,
        app_token="br-on-token-12345678",
    )
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.resolved_db_url)
    command.upgrade(cfg, "head")
    init_db(settings)
    hdr = {"Authorization": f"Bearer {settings.get_or_create_token()}"}
    try:
        with TestClient(create_app(settings)) as client:
            p1 = client.post(
                "/api/v1/projects",
                headers=hdr,
                json={"name": "BR1", "key": "BRONE", "scope_acknowledged": True},
            ).json()["data"]["id"]
            p2 = client.post(
                "/api/v1/projects",
                headers=hdr,
                json={"name": "BR2", "key": "BRTWO", "scope_acknowledged": True},
            ).json()["data"]["id"]

            # Create, list, revise, and export workflow
            wf = client.post(
                f"/api/v1/projects/{p1}/workflows",
                headers=hdr,
                json={
                    "title": "Smoke Nav",
                    "plan": {
                        "schema_version": 1,
                        "adapter": "web",
                        "name": "Smoke Nav",
                        "steps": [{"action": "navigate", "path": "/"}],
                    },
                },
            ).json()["data"]
            listed = client.get(f"/api/v1/projects/{p1}/workflows", headers=hdr).json()["data"]
            assert len(listed) == 1 and listed[0]["id"] == wf["id"]

            rev = client.patch(
                f"/api/v1/projects/{p1}/workflows/{wf['id']}",
                headers=hdr,
                json={
                    "expected_version": wf["version"],
                    "title": "Smoke Nav v2",
                    "plan": {
                        "schema_version": 1,
                        "adapter": "web",
                        "name": "Smoke Nav v2",
                        "steps": [
                            {"action": "navigate", "path": "/"},
                            {"action": "assert_url", "expected": "/"},
                        ],
                    },
                },
            )
            assert rev.status_code == 200 and rev.json()["data"]["revision_no"] == 2

            exp = client.get(
                f"/api/v1/projects/{p1}/workflows/{wf['id']}/export-python", headers=hdr
            )
            assert exp.status_code == 200 and "REVIEW-ONLY" in exp.text

            # List workflow runs, observations, findings
            assert (
                client.get(f"/api/v1/projects/{p1}/workflow-runs", headers=hdr).json()["data"] == []
            )
            assert (
                client.get(f"/api/v1/projects/{p1}/observations", headers=hdr).json()["data"] == []
            )
            assert (
                client.get(
                    f"/api/v1/projects/{p1}/findings", headers=hdr, params={"status_filter": "NEW"}
                ).json()["data"]
                == []
            )

            # Evidence download guards: cross-project key, missing record, missing disk file
            assert (
                client.get(
                    f"/api/v1/projects/{p1}/evidence/{p2}/missing.png", headers=hdr
                ).status_code
                == 404
            )
            assert (
                client.get(
                    f"/api/v1/projects/{p1}/evidence/{p1}/missing.png", headers=hdr
                ).status_code
                == 404
            )
            sf = get_session_factory()
            with sf() as db:
                db.add(
                    Observation(
                        project_id=p1,
                        source="browser",
                        route="/",
                        check_key="chk",
                        screenshot_key=f"{p1}/ghost.png",
                    )
                )
                db.commit()
            assert (
                client.get(
                    f"/api/v1/projects/{p1}/evidence/{p1}/ghost.png", headers=hdr
                ).status_code
                == 404
            )

            # Cross-project stop session denied
            assert (
                client.post(
                    f"/api/v1/projects/{p2}/browser/sessions/nonexistent/stop", headers=hdr
                ).status_code
                == 404
            )
    finally:
        get_engine().dispose()
