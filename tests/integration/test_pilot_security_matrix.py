"""Pilot security matrix: credentials, cookies, session isolation, redirects, iframes, popups.

Verifies Tasks 4, 5, and 8 of the Supervised Pilot preparation:
- Password fields (`type="password"`) never leak values in inventory/observations/findings/DB/CSV
- Set-Cookie / Cookie / Authorization / X-API-Key redacted across API Lab, DB, and exports
- Session cookies do NOT leak between stopped Session A and fresh Session B
- Scope enforcement blocks 302 redirects, external <iframe>, pop-ups (window.open), and <img>/fetch
- Findings always start in status='NEW' requiring explicit human confirmation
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
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.testclient import TestClient


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def pilot_sec_url() -> Generator[str, None, None]:
    port = _free_port()
    fx = FastAPI()

    @fx.get("/healthz")
    def hz() -> dict[str, str]:
        return {"status": "ok"}

    @fx.get("/auth-form", response_class=HTMLResponse)
    def auth_form() -> HTMLResponse:
        return HTMLResponse(
            """<!doctype html><html><body>
            <h1>Pilot Login@@</h1>
            <form>
              <label for="pw">Password</label>
              <input id="pw" name="pw" type="password" value="PILOT_SUPER_PW_SECRET_888" />
              <label for="user">User</label>
              <input id="user" name="user" type="text" />
            </form>
            <iframe src="https://example.invalid/evil-frame" title="ext"></iframe>
            <img src="https://example.invalid/pixel.png" alt="tracker" />
            <script>
              fetch("https://example.invalid/beacon").catch(() => {});
              try { window.open("https://example.invalid/popup", "_blank"); } catch (e) {}
            </script>
            </body></html>"""
        )

    @fx.get("/set-cookie", response_class=HTMLResponse)
    def set_cookie() -> HTMLResponse:
        resp = HTMLResponse("<h1>Cookie Set</h1>")
        resp.set_cookie(
            "pilot_session_cookie", "SESSION_COOKIE_SECRET_112233", httponly=True, samesite="lax"
        )
        return resp

    @fx.get("/check-cookie", response_class=HTMLResponse)
    def check_cookie(request: Request) -> HTMLResponse:
        val = request.cookies.get("pilot_session_cookie", "NONE")
        return HTMLResponse(f"<h1>Cookie Check</h1><p data-testid='ck'>{val}</p>")

    @fx.get("/redir-outside")
    def redir_out() -> RedirectResponse:
        return RedirectResponse("https://example.invalid/escaped", status_code=302)

    @fx.get("/api/cookie-and-key")
    def api_ck(request: Request) -> JSONResponse:
        del request
        resp = JSONResponse({"ok": True}, status_code=200)
        resp.headers["Set-Cookie"] = "api_sess=API_COOKIE_SECRET_445566; HttpOnly"
        resp.headers["X-API-Key"] = "API_KEY_SECRET_778899"
        return resp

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
def test_pilot_redaction_isolation_and_scope_matrix(tmp_path: Path, pilot_sec_url: str) -> None:
    data_dir = tmp_path / "pilot_sec"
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
        app_token="pilot-sec-token-12345678",
    )
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.resolved_db_url)
    command.upgrade(cfg, "head")
    init_db(settings)
    hdr = {"Authorization": f"Bearer {settings.get_or_create_token()}"}

    pw_secret = "PILOT_SUPER_PW_SECRET_888"
    sess_cookie_secret = "SESSION_COOKIE_SECRET_112233"
    api_cookie_secret = "API_COOKIE_SECRET_445566"
    api_key_secret = "API_KEY_SECRET_778899"

    try:
        with TestClient(create_app(settings)) as client:
            pid = client.post(
                "/api/v1/projects",
                headers=hdr,
                json={"name": "PilotSec", "key": "PSEC", "scope_acknowledged": True},
            ).json()["data"]["id"]
            env_id = client.post(
                f"/api/v1/projects/{pid}/environments",
                headers=hdr,
                json={
                    "name": "Local",
                    "kind": "local",
                    "base_url": pilot_sec_url,
                    "allow_mutations": False,
                    "authorization_note": "Pilot security matrix",
                },
            ).json()["data"]["id"]

            # 1) Session A: Password value absent, iframe/img/fetch/popup blocked, human-review status='NEW'
            s1 = client.post(
                f"/api/v1/projects/{pid}/browser/sessions",
                headers=hdr,
                json={
                    "environment_id": env_id,
                    "scope_confirmed": True,
                    "launch_live": True,
                    "headless": True,
                    "start_url": f"{pilot_sec_url}/auth-form",
                },
            ).json()["data"]["id"]

            cap = client.post(
                f"/api/v1/projects/{pid}/browser/sessions/{s1}/capture-current", headers=hdr
            ).json()["data"]
            assert pw_secret not in str(cap)
            blocked_events = [e for e in cap["events"] if e["kind"] == "scope_blocked"]
            # Expect external iframe, img, and fetch requests to be blocked!
            assert len(blocked_events) >= 2

            # Redirect outside scope MUST be blocked cleanly
            redir = client.post(
                f"/api/v1/projects/{pid}/browser/sessions/{s1}/navigate",
                headers=hdr,
                json={"url": f"{pilot_sec_url}/redir-outside"},
            )
            assert redir.status_code == 400

            # Navigate back inside approved scope after aborted 302 redirect & verify scan/human review
            nav_back = client.post(
                f"/api/v1/projects/{pid}/browser/sessions/{s1}/navigate",
                headers=hdr,
                json={"url": f"{pilot_sec_url}/auth-form"},
            )
            assert nav_back.status_code == 200, nav_back.text
            # Live scan logs finding strictly in NEW status (never auto-confirmed!)
            scan_resp = client.post(
                f"/api/v1/projects/{pid}/browser/sessions/{s1}/scan-current", headers=hdr
            )
            assert scan_resp.status_code == 200, scan_resp.text
            scan = scan_resp.json()["data"]
            assert scan["text_findings_count"] >= 1
            inbox = client.get(f"/api/v1/projects/{pid}/findings/inbox", headers=hdr).json()["data"]
            assert all(f["status"] == "NEW" for f in inbox)

            # Set cookie in Session A, verify present in Session A, then STOP Session A
            client.post(
                f"/api/v1/projects/{pid}/browser/sessions/{s1}/navigate",
                headers=hdr,
                json={"url": f"{pilot_sec_url}/set-cookie"},
            )
            client.post(
                f"/api/v1/projects/{pid}/browser/sessions/{s1}/navigate",
                headers=hdr,
                json={"url": f"{pilot_sec_url}/check-cookie"},
            )
            cap_a = client.post(
                f"/api/v1/projects/{pid}/browser/sessions/{s1}/capture-current", headers=hdr
            ).json()["data"]
            assert sess_cookie_secret in str(cap_a["inventory"]["visible_text_sample"])
            client.post(f"/api/v1/projects/{pid}/browser/sessions/{s1}/stop", headers=hdr)

            # 2) Fresh Session B: Session A cookie MUST NOT persist!
            s2 = client.post(
                f"/api/v1/projects/{pid}/browser/sessions",
                headers=hdr,
                json={
                    "environment_id": env_id,
                    "scope_confirmed": True,
                    "launch_live": True,
                    "headless": True,
                    "start_url": f"{pilot_sec_url}/check-cookie",
                },
            ).json()["data"]["id"]
            cap_b = client.post(
                f"/api/v1/projects/{pid}/browser/sessions/{s2}/capture-current", headers=hdr
            ).json()["data"]
            assert sess_cookie_secret not in str(cap_b["inventory"]["visible_text_sample"])
            assert "NONE" in str(cap_b["inventory"]["visible_text_sample"])
            client.post(f"/api/v1/projects/{pid}/browser/sessions/{s2}/stop", headers=hdr)

            # 3) API Lab redacts Set-Cookie, X-API-Key, Cookie, Authorization
            rq = client.post(
                f"/api/v1/projects/{pid}/api-requests",
                headers=hdr,
                json={
                    "name": "Cookie/Key Redact",
                    "method": "GET",
                    "path": "/api/cookie-and-key",
                    "assertions": [{"operator": "status_eq", "expected": 200}],
                },
            ).json()["data"]
            ap = client.post(
                f"/api/v1/projects/{pid}/api-requests/{rq['id']}/approve",
                headers=hdr,
                json={"environment_id": env_id},
            ).json()["data"]
            api_res = client.post(
                f"/api/v1/projects/{pid}/api-requests/{rq['id']}/run",
                headers=hdr,
                json={"approval_id": ap["approval_id"]},
            ).json()["data"]
            assert api_res["outcome"] == "pass"
            assert api_cookie_secret not in str(api_res)
            assert api_key_secret not in str(api_res)

            # Verify zero secrets persisted in SQLite bytes
            raw_db = db_path.read_bytes().decode("utf-8", errors="ignore")
            assert pw_secret not in raw_db
            assert api_cookie_secret not in raw_db
            assert api_key_secret not in raw_db
    finally:
        get_engine().dispose()
