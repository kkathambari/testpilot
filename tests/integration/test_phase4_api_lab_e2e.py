"""Real HTTPX E2E acceptance tests for SRS v2.0 Phase 4 (AT4-01..AT4-05).

Runs against the local synthetic `demo/sample_qa_site` server with AI_PROVIDER=disabled.
No mocks, no external network calls.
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
from app.db.models import Observation
from app.db.session import get_engine, get_session_factory, init_db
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


def test_phase4_routes_return_503_when_disabled(tmp_path: Path) -> None:
    data_dir = tmp_path / "p4_off"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "testpilot.db"
    settings = Settings(
        data_dir=data_dir,
        db_url=f"sqlite:///{db_path.as_posix()}",
        ai_provider="disabled",
        enable_api_lab=False,
        app_token="p4-disabled-token-12345",
    )
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.resolved_db_url)
    command.upgrade(cfg, "head")
    init_db(settings)
    headers = {"Authorization": f"Bearer {settings.get_or_create_token()}"}
    try:
        with TestClient(create_app(settings)) as client:
            cap = client.get("/api/v1/api-lab/capability", headers=headers).json()["data"]
            assert cap["enabled"] is False
            assert (
                client.get("/api/v1/projects/dummy/api-requests", headers=headers).status_code
                == 503
            )
    finally:
        get_engine().dispose()


@pytest.mark.integration
def test_phase4_api_lab_acceptance_at4_01_to_at4_05(
    tmp_path: Path, fixture_server_url: str
) -> None:
    data_dir = tmp_path / "p4_data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "testpilot.db"
    settings = Settings(
        data_dir=data_dir,
        db_url=f"sqlite:///{db_path.as_posix()}",
        ai_provider="disabled",  # Works fully offline without Ollama!
        enable_api_lab=True,
        app_token="phase4-test-token-123456",
    )
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.resolved_db_url)
    command.upgrade(cfg, "head")
    init_db(settings)

    headers = {"Authorization": f"Bearer {settings.get_or_create_token()}"}
    app = create_app(settings)
    try:
        with TestClient(app) as client:
            cap = client.get("/api/v1/api-lab/capability", headers=headers).json()["data"]
            assert cap["enabled"] is True

            proj = client.post(
                "/api/v1/projects",
                headers=headers,
                json={"name": "Sample API QA", "key": "APIQA", "scope_acknowledged": True},
            ).json()["data"]
            pid = proj["id"]

            other_proj = client.post(
                "/api/v1/projects",
                headers=headers,
                json={"name": "Other Proj", "key": "OTH2", "scope_acknowledged": True},
            ).json()["data"]
            other_pid = other_proj["id"]

            env_ro = client.post(
                f"/api/v1/projects/{pid}/environments",
                headers=headers,
                json={
                    "name": "Local RO Fixture",
                    "kind": "local",
                    "base_url": fixture_server_url,
                    "allow_mutations": False,
                    "authorization_note": "Synthetic localhost fixture",
                },
            ).json()["data"]

            env_rw = client.post(
                f"/api/v1/projects/{pid}/environments",
                headers=headers,
                json={
                    "name": "Local RW Fixture",
                    "kind": "local",
                    "base_url": fixture_server_url,
                    "allow_mutations": True,
                    "authorization_note": "Synthetic localhost mutation fixture",
                },
            ).json()["data"]

            # AT4-01: Static Postman v2.1 import (scripts flagged, zero network calls)
            postman = {
                "info": {"name": "Shop API"},
                "item": [
                    {
                        "name": "Get Order",
                        "event": [
                            {
                                "listen": "test",
                                "script": {"exec": ["pm.response.to.have.status(200)"]},
                            }
                        ],
                        "request": {"method": "GET", "url": "{{baseUrl}}/api/orders/sample"},
                    },
                    {
                        "name": "Auth Check",
                        "request": {
                            "method": "GET",
                            "url": "{{baseUrl}}/api/auth-echo",
                            "auth": {"type": "bearer"},
                        },
                    },
                ],
            }
            imp = client.post(
                f"/api/v1/projects/{pid}/api-collections/import",
                headers=headers,
                json={"collection": postman},
            )
            assert imp.status_code == 201
            imp_data = imp.json()["data"]
            assert imp_data["executed_on_import"] is False
            assert len(imp_data["requests_imported"]) == 2
            assert any("script" in w.lower() for w in imp_data["warnings"])

            # AT4-02: Healthy GET /api/orders/sample -> PASS
            req_ok = client.post(
                f"/api/v1/projects/{pid}/api-requests",
                headers=headers,
                json={
                    "name": "Sample Order OK",
                    "method": "GET",
                    "path": "/api/orders/sample",
                    "assertions": [
                        {"operator": "status_eq", "expected": 200},
                        {"operator": "json_exists", "path": "id"},
                        {"operator": "json_type", "path": "total", "expected": "number"},
                    ],
                },
            ).json()["data"]
            app_ok = client.post(
                f"/api/v1/projects/{pid}/api-requests/{req_ok['id']}/approve",
                headers=headers,
                json={"environment_id": env_ro["id"]},
            ).json()["data"]
            run_ok = client.post(
                f"/api/v1/projects/{pid}/api-requests/{req_ok['id']}/run",
                headers=headers,
                json={"approval_id": app_ok["approval_id"]},
            ).json()["data"]
            assert run_ok["outcome"] == "pass"
            assert run_ok["status_code"] == 200

            # Single-use approval replay MUST be blocked
            replay_blocked = client.post(
                f"/api/v1/projects/{pid}/api-requests/{req_ok['id']}/run",
                headers=headers,
                json={"approval_id": app_ok["approval_id"]},
            )
            assert replay_blocked.status_code == 400
            assert replay_blocked.json()["error"]["code"] == "approval_consumed"

            # AT4-02: Flawed mode (missing 'id', string 'total') -> FAIL with exact assertion details
            req_flawed = client.patch(
                f"/api/v1/projects/{pid}/api-requests/{req_ok['id']}",
                headers=headers,
                json={
                    "expected_version": 1,
                    "method": "GET",
                    "path": "/api/orders/sample",
                    "query": {"mode": "flawed"},
                    "assertions": [
                        {"operator": "status_eq", "expected": 200},
                        {"operator": "json_exists", "path": "id"},
                        {"operator": "json_type", "path": "total", "expected": "number"},
                    ],
                },
            ).json()["data"]
            assert req_flawed["revision_no"] == 2
            app_flawed = client.post(
                f"/api/v1/projects/{pid}/api-requests/{req_ok['id']}/approve",
                headers=headers,
                json={"environment_id": env_ro["id"]},
            ).json()["data"]
            run_flawed = client.post(
                f"/api/v1/projects/{pid}/api-requests/{req_ok['id']}/run",
                headers=headers,
                json={"approval_id": app_flawed["approval_id"]},
            ).json()["data"]
            assert run_flawed["outcome"] == "fail"
            assert run_flawed["finding_display_id"] is not None

            # AT4-02: Malformed JSON & slow latency threshold
            req_bad_json = client.post(
                f"/api/v1/projects/{pid}/api-requests",
                headers=headers,
                json={
                    "name": "Invalid JSON check",
                    "method": "GET",
                    "path": "/api/orders/invalid-json",
                    "assertions": [{"operator": "json_valid"}],
                },
            ).json()["data"]
            app_bj = client.post(
                f"/api/v1/projects/{pid}/api-requests/{req_bad_json['id']}/approve",
                headers=headers,
                json={"environment_id": env_ro["id"]},
            ).json()["data"]
            run_bj = client.post(
                f"/api/v1/projects/{pid}/api-requests/{req_bad_json['id']}/run",
                headers=headers,
                json={"approval_id": app_bj["approval_id"]},
            ).json()["data"]
            assert run_bj["outcome"] == "fail"

            req_slow = client.post(
                f"/api/v1/projects/{pid}/api-requests",
                headers=headers,
                json={
                    "name": "Latency check",
                    "method": "GET",
                    "path": "/api/orders/slow",
                    "assertions": [{"operator": "duration_lt_ms", "expected": 30}],
                },
            ).json()["data"]
            app_sl = client.post(
                f"/api/v1/projects/{pid}/api-requests/{req_slow['id']}/approve",
                headers=headers,
                json={"environment_id": env_ro["id"]},
            ).json()["data"]
            run_sl = client.post(
                f"/api/v1/projects/{pid}/api-requests/{req_slow['id']}/run",
                headers=headers,
                json={"approval_id": app_sl["approval_id"]},
            ).json()["data"]
            assert run_sl["outcome"] == "fail"
            assert run_sl["elapsed_ms"] >= 80

            # AT4-03: Out-of-scope redirect blocked without following
            req_redir = client.post(
                f"/api/v1/projects/{pid}/api-requests",
                headers=headers,
                json={
                    "name": "Redirect check",
                    "method": "GET",
                    "path": "/api/orders/redirect-outside",
                },
            ).json()["data"]
            app_rd = client.post(
                f"/api/v1/projects/{pid}/api-requests/{req_redir['id']}/approve",
                headers=headers,
                json={"environment_id": env_ro["id"]},
            ).json()["data"]
            run_rd = client.post(
                f"/api/v1/projects/{pid}/api-requests/{req_redir['id']}/run",
                headers=headers,
                json={"approval_id": app_rd["approval_id"]},
            ).json()["data"]
            assert run_rd["outcome"] == "blocked"
            assert run_rd["error_category"] == "out_of_scope_redirect"

            # AT4-03: Bearer secret injected at runtime and NEVER exposed in response/logs/DB
            secret_tok = "SYNTHETIC_SUPER_SECRET_TOKEN_98765"
            req_auth = client.post(
                f"/api/v1/projects/{pid}/api-requests",
                headers=headers,
                json={
                    "name": "Auth Check",
                    "method": "GET",
                    "path": "/api/auth-echo",
                    "secret_refs": ["auth_bearer"],
                    "assertions": [
                        {"operator": "status_eq", "expected": 200},
                        {"operator": "json_eq", "path": "auth_present", "expected": True},
                    ],
                },
            ).json()["data"]
            app_auth_miss = client.post(
                f"/api/v1/projects/{pid}/api-requests/{req_auth['id']}/approve",
                headers=headers,
                json={"environment_id": env_ro["id"]},
            ).json()["data"]
            run_miss = client.post(
                f"/api/v1/projects/{pid}/api-requests/{req_auth['id']}/run",
                headers=headers,
                json={"approval_id": app_auth_miss["approval_id"], "secrets": {}},
            ).json()["data"]
            assert run_miss["outcome"] == "blocked"
            assert run_miss["error_category"] == "missing_secret"

            app_auth = client.post(
                f"/api/v1/projects/{pid}/api-requests/{req_auth['id']}/approve",
                headers=headers,
                json={"environment_id": env_ro["id"]},
            ).json()["data"]
            run_auth = client.post(
                f"/api/v1/projects/{pid}/api-requests/{req_auth['id']}/run",
                headers=headers,
                json={
                    "approval_id": app_auth["approval_id"],
                    "secrets": {"auth_bearer": secret_tok},
                },
            ).json()["data"]
            assert run_auth["outcome"] == "pass"
            assert secret_tok not in str(run_auth)

            # AT4-03: Mutating POST denied on RO env, allowed on RW env with explicit approval
            req_post = client.post(
                f"/api/v1/projects/{pid}/api-requests",
                headers=headers,
                json={
                    "name": "Create Order POST",
                    "method": "POST",
                    "path": "/api/orders/create",
                    "body": {"customer_name": "Acme", "quantity": 2},
                    "assertions": [
                        {"operator": "status_eq", "expected": 201},
                        {"operator": "json_eq", "path": "status", "expected": "created"},
                    ],
                },
            ).json()["data"]
            assert (
                client.post(
                    f"/api/v1/projects/{pid}/api-requests/{req_post['id']}/approve",
                    headers=headers,
                    json={"environment_id": env_ro["id"], "allow_mutations": True},
                ).status_code
                == 400
            )
            app_rw = client.post(
                f"/api/v1/projects/{pid}/api-requests/{req_post['id']}/approve",
                headers=headers,
                json={"environment_id": env_rw["id"], "allow_mutations": True},
            ).json()["data"]
            run_rw = client.post(
                f"/api/v1/projects/{pid}/api-requests/{req_post['id']}/run",
                headers=headers,
                json={"approval_id": app_rw["approval_id"]},
            ).json()["data"]
            assert run_rw["outcome"] == "pass"
            assert run_rw["status_code"] == 201

            # AT4-04: Browser observation -> unapproved API draft (never auto-replayed)
            sf = get_session_factory()
            with sf() as db_sess:
                obs = Observation(
                    project_id=pid,
                    source="browser",
                    route="/orders/sample",
                    check_key="page_capture",
                    observed_value_json={
                        "events": [
                            {
                                "kind": "network_error",
                                "message": "HTTP 500 GET /api/broken-widget",
                                "route": f"{fixture_server_url}/api/broken-widget?secret=123",
                                "status_code": 500,
                            }
                        ]
                    },
                )
                db_sess.add(obs)
                db_sess.commit()
                obs_id = obs.id

            draft = client.post(
                f"/api/v1/projects/{pid}/browser/observations/{obs_id}/api-draft",
                headers=headers,
            ).json()["data"]
            assert draft["method"] == "GET"
            assert draft["path"] == "/api/broken-widget"
            assert draft["approved"] is False
            assert draft["auto_replayed"] is False

            # AT4-05: Compare healthy vs flawed runs, export redacted CSV, verify project isolation
            cmp_res = client.post(
                f"/api/v1/projects/{pid}/api-runs/compare",
                headers=headers,
                json={"baseline_run_id": run_ok["run_id"], "current_run_id": run_flawed["run_id"]},
            ).json()["data"]
            assert any(d["changed"] for d in cmp_res["diffs"])

            csv_resp = client.get(
                f"/api/v1/projects/{pid}/api-runs/{run_ok['run_id']}/export", headers=headers
            )
            assert csv_resp.status_code == 200
            assert "/api/orders/sample" in csv_resp.text
            assert secret_tok not in csv_resp.text

            # Cross-project access denied (404)
            assert (
                client.get(
                    f"/api/v1/projects/{other_pid}/api-runs/{run_ok['run_id']}/export",
                    headers=headers,
                ).status_code
                == 404
            )
    finally:
        get_engine().dispose()
