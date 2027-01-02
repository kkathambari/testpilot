"""Real Playwright Chromium E2E acceptance tests for Phase 2 (AT2-01..AT2-06).

Runs against the local synthetic `demo/sample_qa_site` server (NO mocks, NO external sites).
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


@pytest.mark.integration
def test_phase2_real_playwright_acceptance_at2_01_to_at2_06(
    tmp_path: Path, fixture_server_url: str
) -> None:
    data_dir = tmp_path / "p2_data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "testpilot.db"
    settings = Settings(
        data_dir=data_dir,
        db_url=f"sqlite:///{db_path.as_posix()}",
        ai_provider="disabled",  # AT2-06: works fully with AI OFF!
        enable_browser=True,
        app_token="phase2-test-token-123456",
    )
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.resolved_db_url)
    command.upgrade(cfg, "head")
    init_db(settings)

    headers = {"Authorization": f"Bearer {settings.get_or_create_token()}"}
    app = create_app(settings)
    try:
        with TestClient(app) as client:
            cap = client.get("/api/v1/browser/capability", headers=headers).json()["data"]
            assert cap["enabled"] is True
            assert cap["playwright_installed"] is True

            proj = client.post(
                "/api/v1/projects",
                headers=headers,
                json={"name": "Sample Shop Browser QA", "key": "WEBQA", "scope_acknowledged": True},
            ).json()["data"]
            pid = proj["id"]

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

            # AT2-01: Start session (requires scope_confirmed=True)
            assert (
                client.post(
                    f"/api/v1/projects/{pid}/browser/sessions",
                    headers=headers,
                    json={"environment_id": env["id"], "scope_confirmed": False},
                ).status_code
                == 400
            )
            sess = client.post(
                f"/api/v1/projects/{pid}/browser/sessions",
                headers=headers,
                json={"environment_id": env["id"], "scope_confirmed": True},
            ).json()["data"]
            sid = sess["id"]

            # AT2-01: Capture flawed page -> detects broken image, console error, HTTP 500, screenshot
            cap_res = client.post(
                f"/api/v1/projects/{pid}/browser/sessions/{sid}/capture",
                headers=headers,
                json={"url": f"{fixture_server_url}/orders/sample?mode=flawed", "headless": True},
            )
            assert cap_res.status_code == 200
            cdata = cap_res.json()["data"]
            counts = cdata["inventory"]["counts"]
            assert counts["controls_total"] >= 6  # nav links + button
            assert counts["broken_images"] >= 1
            ev_kinds = {e["kind"] for e in cdata["events"]}
            assert "console_error" in ev_kinds
            assert "network_error" in ev_kinds

            # Evidence download works and rejects cross-project paths
            png = client.get(
                f"/api/v1/projects/{pid}/evidence/{cdata['screenshot_key']}", headers=headers
            )
            assert png.status_code == 200
            assert png.content.startswith(b"\x89PNG")
            assert (
                client.get(
                    f"/api/v1/projects/wrong-proj/evidence/{cdata['screenshot_key']}",
                    headers=headers,
                ).status_code
                == 404
            )

            # AT2-04: Out-of-scope URL & redirect blocked
            assert (
                client.post(
                    f"/api/v1/projects/{pid}/browser/sessions/{sid}/capture",
                    headers=headers,
                    json={"url": "https://example.invalid/blocked", "headless": True},
                ).status_code
                == 400
            )
            redir = client.post(
                f"/api/v1/projects/{pid}/browser/sessions/{sid}/capture",
                headers=headers,
                json={"url": f"{fixture_server_url}/redirect-outside", "headless": True},
            )
            assert redir.status_code == 400

            assert (
                client.post(
                    f"/api/v1/projects/{pid}/browser/sessions/{sid}/stop", headers=headers
                ).status_code
                == 200
            )

            # AT2-03: Healthy workflow PASS
            wf_ok = client.post(
                f"/api/v1/projects/{pid}/workflows",
                headers=headers,
                json={
                    "title": "View order details",
                    "plan": {
                        "schema_version": 1,
                        "adapter": "web",
                        "name": "View order details",
                        "allow_mutations": False,
                        "steps": [
                            {"action": "navigate", "path": "/orders"},
                            {
                                "action": "click",
                                "locator": {"by": "role", "role": "link", "value": "Sample order"},
                            },
                            {
                                "action": "assert_visible",
                                "locator": {
                                    "by": "role",
                                    "role": "heading",
                                    "value": "Order details",
                                },
                            },
                        ],
                    },
                },
            ).json()["data"]
            app_ok = client.post(
                f"/api/v1/projects/{pid}/workflows/{wf_ok['id']}/approve",
                headers=headers,
                json={"environment_id": env["id"], "allow_mutations": False},
            ).json()["data"]
            run_ok = client.post(
                f"/api/v1/projects/{pid}/workflows/{wf_ok['id']}/run",
                headers=headers,
                json={"approval_id": app_ok["approval_id"], "headless": True},
            ).json()["data"]
            assert run_ok["outcome"] == "pass"

            # AT2-04: Consumed single-use approval rejected on replay
            assert (
                client.post(
                    f"/api/v1/projects/{pid}/workflows/{wf_ok['id']}/run",
                    headers=headers,
                    json={"approval_id": app_ok["approval_id"], "headless": True},
                ).status_code
                == 400
            )

            # AT2-03: Flawed order page -> assertion FAIL with screenshot evidence
            wf_fail = client.post(
                f"/api/v1/projects/{pid}/workflows",
                headers=headers,
                json={
                    "title": "Flawed order heading check",
                    "plan": {
                        "schema_version": 1,
                        "adapter": "web",
                        "name": "Flawed order heading check",
                        "allow_mutations": False,
                        "steps": [
                            {"action": "navigate", "path": "/orders/sample?mode=flawed"},
                            {
                                "action": "assert_visible",
                                "locator": {
                                    "by": "role",
                                    "role": "heading",
                                    "value": "Order details",
                                },
                            },
                        ],
                    },
                },
            ).json()["data"]
            app_fail = client.post(
                f"/api/v1/projects/{pid}/workflows/{wf_fail['id']}/approve",
                headers=headers,
                json={"environment_id": env["id"], "allow_mutations": False},
            ).json()["data"]
            run_fail = client.post(
                f"/api/v1/projects/{pid}/workflows/{wf_fail['id']}/run",
                headers=headers,
                json={"approval_id": app_fail["approval_id"], "headless": True},
            ).json()["data"]
            assert run_fail["outcome"] == "fail"
            assert run_fail["steps"][-1]["error_category"] == "assertion"
            assert run_fail["steps"][-1]["screenshot_key"]

            # AT2-05: Missing locator -> BLOCKED (not FAIL!)
            wf_blk = client.post(
                f"/api/v1/projects/{pid}/workflows",
                headers=headers,
                json={
                    "title": "Missing locator check",
                    "plan": {
                        "schema_version": 1,
                        "adapter": "web",
                        "name": "Missing locator check",
                        "allow_mutations": False,
                        "steps": [
                            {"action": "navigate", "path": "/orders"},
                            {
                                "action": "click",
                                "locator": {
                                    "by": "role",
                                    "role": "button",
                                    "value": "NoSuchButton",
                                },
                            },
                        ],
                    },
                },
            ).json()["data"]
            app_blk = client.post(
                f"/api/v1/projects/{pid}/workflows/{wf_blk['id']}/approve",
                headers=headers,
                json={"environment_id": env["id"], "allow_mutations": False},
            ).json()["data"]
            run_blk = client.post(
                f"/api/v1/projects/{pid}/workflows/{wf_blk['id']}/run",
                headers=headers,
                json={"approval_id": app_blk["approval_id"], "headless": True},
            ).json()["data"]
            assert run_blk["outcome"] == "blocked"
            assert run_blk["steps"][-1]["error_category"] == "locator"

            # AT2-06: Export review-only Python + review Finding
            py_exp = client.get(
                f"/api/v1/projects/{pid}/workflows/{wf_ok['id']}/export-python", headers=headers
            )
            assert py_exp.status_code == 200
            assert "REVIEW-ONLY" in py_exp.text

            findings = client.get(f"/api/v1/projects/{pid}/findings", headers=headers).json()[
                "data"
            ]
            assert len(findings) >= 4  # console + network + broken img + assertion fail + blocked
            reviewed = client.post(
                f"/api/v1/projects/{pid}/findings/{findings[0]['id']}/review",
                headers=headers,
                json={
                    "expected_version": findings[0]["version"],
                    "status": "CONFIRMED",
                    "review_note": "Verified on fixture",
                },
            )
            assert reviewed.status_code == 200
            assert reviewed.json()["data"]["status"] == "CONFIRMED"
    finally:
        get_engine().dispose()
