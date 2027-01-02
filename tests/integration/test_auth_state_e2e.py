"""End-to-end tests for reusable in-memory staging Playwright auth state (v1.1.0)."""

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
from app.runners.auth_state_store import auth_state_store
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

COOKIE_SECRET = "AUTH_COOKIE_SECRET_V11_777"
LS_SECRET = "LS_SECRET_V11_888"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def auth_fixture_url() -> Generator[str, None, None]:
    fx = FastAPI()

    @fx.get("/healthz")
    def hz() -> dict[str, str]:
        return {"status": "ok"}

    @fx.get("/login", response_class=HTMLResponse)
    def login() -> HTMLResponse:
        resp = HTMLResponse(
            f"""<!doctype html><html><head><title>Signed In</title></head><body>
<h1>Login Success</h1>
<script>localStorage.setItem('tp_ls', '{LS_SECRET}');</script>
<a href="/protected">Go Protected</a>
</body></html>"""
        )
        resp.set_cookie("tp_sess", COOKIE_SECRET, httponly=True, path="/")
        return resp

    @fx.get("/protected", response_class=HTMLResponse)
    def protected(request: Request) -> HTMLResponse:
        ok = request.cookies.get("tp_sess") == COOKIE_SECRET
        msg = "WELCOME_AUTH_OK" if ok else "LOGIN_REQUIRED"
        return HTMLResponse(
            f"""<!doctype html><html><head><title>{msg}</title></head><body>
<h1 id="status">{msg}</h1>
</body></html>"""
        )

    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(fx, host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    url = f"http://127.0.0.1:{port}"
    for _ in range(40):
        try:
            if httpx.get(f"{url}/healthz", timeout=1, trust_env=False).status_code == 200:
                break
        except Exception:
            time.sleep(0.1)
    yield url
    srv.should_exit = True
    th.join(timeout=5)


@pytest.mark.integration
def test_staging_auth_state_reuse_isolation_and_zero_persistence(
    tmp_path: Path, auth_fixture_url: str
) -> None:
    auth_state_store.clear_all()
    data_dir = tmp_path / "auth_state_e2e"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "testpilot.db"
    settings = Settings(
        data_dir=data_dir,
        db_url=f"sqlite:///{db_path.as_posix()}",
        ai_provider="disabled",
        enable_browser=True,
        enable_ui_checks=True,
        memory_safeguards_enabled=False,
        app_token="auth-state-token-12345678",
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
                json={"name": "P1", "key": "AP1", "scope_acknowledged": True},
            ).json()["data"]["id"]
            p2 = client.post(
                "/api/v1/projects",
                headers=hdr,
                json={"name": "P2", "key": "AP2", "scope_acknowledged": True},
            ).json()["data"]["id"]
            env1 = client.post(
                f"/api/v1/projects/{p1}/environments",
                headers=hdr,
                json={
                    "name": "Staging",
                    "kind": "local",
                    "base_url": auth_fixture_url,
                    "allow_mutations": False,
                    "authorization_note": "Auth reuse test",
                },
            ).json()["data"]["id"]
            env1_b = client.post(
                f"/api/v1/projects/{p1}/environments",
                headers=hdr,
                json={
                    "name": "OtherQA",
                    "kind": "local",
                    "base_url": auth_fixture_url,
                    "allow_mutations": False,
                    "authorization_note": "Isolation env",
                },
            ).json()["data"]["id"]
            env2 = client.post(
                f"/api/v1/projects/{p2}/environments",
                headers=hdr,
                json={
                    "name": "Staging2",
                    "kind": "local",
                    "base_url": auth_fixture_url,
                    "allow_mutations": False,
                    "authorization_note": "Isolation proj",
                },
            ).json()["data"]["id"]

            # 1) Session A logs in and saves storage_state in memory only
            s1 = client.post(
                f"/api/v1/projects/{p1}/browser/sessions",
                headers=hdr,
                json={
                    "environment_id": env1,
                    "scope_confirmed": True,
                    "launch_live": True,
                    "headless": True,
                    "start_url": f"{auth_fixture_url}/login",
                },
            ).json()["data"]["id"]
            saved_resp = client.post(
                f"/api/v1/projects/{p1}/browser/sessions/{s1}/auth-state/save", headers=hdr
            )
            assert saved_resp.status_code == 200, saved_resp.text
            saved_meta = saved_resp.json()["data"]
            assert saved_meta["has_saved_state"] is True
            assert saved_meta["cookie_count"] >= 1
            assert COOKIE_SECRET not in saved_resp.text
            assert LS_SECRET not in saved_resp.text
            client.post(f"/api/v1/projects/{p1}/browser/sessions/{s1}/stop", headers=hdr)

            # 2) Metadata endpoint exposes zero secrets + strict project/env isolation
            m1 = client.get(
                f"/api/v1/projects/{p1}/browser/environments/{env1}/auth-state", headers=hdr
            ).json()["data"]
            assert m1["has_saved_state"] is True
            assert COOKIE_SECRET not in str(m1)
            assert (
                client.get(
                    f"/api/v1/projects/{p1}/browser/environments/{env1_b}/auth-state", headers=hdr
                ).json()["data"]["has_saved_state"]
                is False
            )
            assert (
                client.get(
                    f"/api/v1/projects/{p2}/browser/environments/{env2}/auth-state", headers=hdr
                ).json()["data"]["has_saved_state"]
                is False
            )
            assert (
                client.get(
                    f"/api/v1/projects/{p2}/browser/environments/{env1}/auth-state", headers=hdr
                ).status_code
                == 404
            )
            assert (
                client.delete(
                    f"/api/v1/projects/{p2}/browser/environments/{env1}/auth-state", headers=hdr
                ).status_code
                == 404
            )

            # 3) Fresh session with reuse_auth_state=False (default) MUST NOT leak cookies
            s2 = client.post(
                f"/api/v1/projects/{p1}/browser/sessions",
                headers=hdr,
                json={
                    "environment_id": env1,
                    "scope_confirmed": True,
                    "launch_live": True,
                    "headless": True,
                    "start_url": f"{auth_fixture_url}/protected",
                },
            ).json()["data"]
            assert s2["title"] == "LOGIN_REQUIRED"
            client.post(f"/api/v1/projects/{p1}/browser/sessions/{s2['id']}/stop", headers=hdr)

            # 4) Fresh session with reuse_auth_state=True reuses saved staging auth state
            s3 = client.post(
                f"/api/v1/projects/{p1}/browser/sessions",
                headers=hdr,
                json={
                    "environment_id": env1,
                    "scope_confirmed": True,
                    "launch_live": True,
                    "headless": True,
                    "reuse_auth_state": True,
                    "start_url": f"{auth_fixture_url}/protected",
                },
            ).json()["data"]
            assert s3["title"] == "WELCOME_AUTH_OK"
            client.post(f"/api/v1/projects/{p1}/browser/sessions/{s3['id']}/stop", headers=hdr)

            # 5) UI scan & workflow replay reuse auth state cleanly
            wf = client.post(
                f"/api/v1/projects/{p1}/workflows",
                headers=hdr,
                json={
                    "title": "Auth Protected Check",
                    "plan": {
                        "schema_version": 1,
                        "adapter": "web",
                        "name": "Auth Protected Check",
                        "steps": [
                            {"action": "navigate", "path": "/protected"},
                            {
                                "action": "assert_text",
                                "locator": {"by": "css", "value": "#status"},
                                "expected": "WELCOME_AUTH_OK",
                            },
                        ],
                    },
                },
            ).json()["data"]
            ap = client.post(
                f"/api/v1/projects/{p1}/workflows/{wf['id']}/approve",
                headers=hdr,
                json={"environment_id": env1},
            ).json()["data"]
            run_out = client.post(
                f"/api/v1/projects/{p1}/workflows/{wf['id']}/run",
                headers=hdr,
                json={"approval_id": ap["approval_id"], "headless": True, "reuse_auth_state": True},
            ).json()["data"]
            assert run_out["outcome"] == "pass"

            # 6) Explicit DELETE wipes saved state immediately
            clr = client.delete(
                f"/api/v1/projects/{p1}/browser/environments/{env1}/auth-state", headers=hdr
            ).json()["data"]
            assert clr["cleared"] is True and clr["has_saved_state"] is False

        # 7) Shutdown cleared any remaining state & ZERO secret bytes hit SQLite DB
        assert auth_state_store.get_metadata(p1, env1)["has_saved_state"] is False
        raw_db = db_path.read_bytes()
        assert COOKIE_SECRET.encode("utf-8") not in raw_db
        assert LS_SECRET.encode("utf-8") not in raw_db
    finally:
        auth_state_store.clear_all()
        get_engine().dispose()
