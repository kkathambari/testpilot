"""Real Playwright E2E test for bounded read-only site crawl + live-pilot regression fixes."""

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
from app.db.models import BrowserSession
from app.db.session import get_engine, get_session_factory, init_db
from app.main import create_app
from app.runners.auth_state_store import auth_state_store
from app.runners.session_manager import PersistentBrowserSession
from app.services.browser_service import recover_interrupted_sessions
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.testclient import TestClient

SESS_TOK = "CRAWL_SESS_SECRET_999"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def crawl_site() -> Generator[tuple[str, set[str]], None, None]:
    fx = FastAPI()
    hits: set[str] = set()

    @fx.get("/healthz")
    def hz() -> dict[str, str]:
        return {"status": "ok"}

    @fx.get("/app/login", response_class=HTMLResponse)
    def login_get() -> HTMLResponse:
        return HTMLResponse(
            """<!doctype html><html><head><title>Login</title></head><body>
<form method="post" action="/app/login">
  <input name="u" value="admin" />
  <button id="go" type="submit">Sign In</button>
</form>
<script>setTimeout(()=>document.getElementById('go').click(), 200);</script>
</body></html>"""
        )

    @fx.post("/app/login")
    def login_post() -> RedirectResponse:
        r = RedirectResponse("/app/dashboard", status_code=302)
        r.set_cookie("sid", SESS_TOK, httponly=True, path="/")
        return r

    def _require_auth(req: Request) -> bool:
        return req.cookies.get("sid") == SESS_TOK

    @fx.get("/app/dashboard", response_class=HTMLResponse)
    def dashboard(request: Request) -> HTMLResponse:
        if not _require_auth(request):
            return RedirectResponse("/app/login", status_code=302)  # type: ignore[return-value]
        hits.add("/app/dashboard")
        return HTMLResponse(
            """<!doctype html><html><head><title>Admin Home</title></head><body>
<h1>Dashboard</h1>
<nav>
  <a href="/app/users">Users</a>
  <a href="/app/settings">Settings</a>
  <a href="/app/logout">Logout</a>
  <a href="/app/users/delete/1">Delete User</a>
  <a href="https://evil.example.com/outside">External</a>
</nav>
</body></html>"""
        )

    @fx.get("/app/users", response_class=HTMLResponse)
    def users(request: Request) -> HTMLResponse:
        if not _require_auth(request):
            return RedirectResponse("/app/login", status_code=302)  # type: ignore[return-value]
        hits.add("/app/users")
        return HTMLResponse(
            """<!doctype html><html><head><title>Users</title></head><body>
<h1>Please recieve updates</h1>
<img src="/app/missing-avatar.png" alt="Missing avatar" />
<a href="/app/dashboard">Back</a>
</body></html>"""
        )

    @fx.get("/app/settings", response_class=HTMLResponse)
    def settings_pg(request: Request) -> HTMLResponse:
        if not _require_auth(request):
            return RedirectResponse("/app/login", status_code=302)  # type: ignore[return-value]
        hits.add("/app/settings")
        return HTMLResponse(
            """<!doctype html><html><head><title>Settings</title>
<style>.clip{width:60px;overflow:hidden;white-space:nowrap;}</style></head><body>
<div class="clip">Very long clipped settings menu label</div>
</body></html>"""
        )

    @fx.get("/app/logout")
    def logout() -> HTMLResponse:
        hits.add("/app/logout")
        return HTMLResponse("<h1>SHOULD NOT HIT LOGOUT</h1>")

    @fx.get("/app/users/delete/1")
    def delete_user() -> HTMLResponse:
        hits.add("/app/users/delete/1")
        return HTMLResponse("<h1>SHOULD NOT HIT DELETE</h1>")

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
    yield url, hits
    srv.should_exit = True
    th.join(timeout=5)


@pytest.mark.integration
def test_supervised_read_only_crawl_and_idle_login_pump(
    tmp_path: Path, crawl_site: tuple[str, set[str]]
) -> None:
    base_url, hits = crawl_site
    hits.clear()
    auth_state_store.clear_all()

    # 1) Regression: idle Playwright pump completes POST -> 302 -> Set-Cookie with zero commands
    live = PersistentBrowserSession(
        session_id="pump-reg-1",
        project_id="p0",
        start_url=f"{base_url}/app/login",
        allowed_origins=[base_url],
        allowed_paths=["/app"],
        headless=True,
    )
    try:
        time.sleep(1.5)
        st = live.call("status")
        assert "/app/dashboard" in st["route"]
        assert st["title"] == "Admin Home"
    finally:
        live.stop()

    hits.clear()
    data_dir = tmp_path / "crawl_e2e"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "testpilot.db"
    cfg_obj = Settings(
        _env_file=None,
        data_dir=data_dir,
        db_url=f"sqlite:///{db_path.as_posix()}",
        ai_provider="disabled",
        enable_browser=True,
        enable_ui_checks=True,
        memory_safeguards_enabled=False,
        memory_profile="custom",
        memory_warn_pct=97,
        memory_suspend_pct=98,
        memory_shutdown_pct=100,
        app_token="crawl-test-token-12345678",
    )
    al_cfg = Config("alembic.ini")
    al_cfg.set_main_option("sqlalchemy.url", cfg_obj.resolved_db_url)
    command.upgrade(al_cfg, "head")
    init_db(cfg_obj)
    hdr = {"Authorization": f"Bearer {cfg_obj.get_or_create_token()}"}

    try:
        with TestClient(create_app(cfg_obj)) as client:
            pid = client.post(
                "/api/v1/projects",
                headers=hdr,
                json={"name": "CrawlP", "key": "CRWL", "scope_acknowledged": True},
            ).json()["data"]["id"]
            env_id = client.post(
                f"/api/v1/projects/{pid}/environments",
                headers=hdr,
                json={
                    "name": "Staging",
                    "kind": "local",
                    "base_url": f"{base_url}/app/login",
                    "allowed_paths": ["/app"],
                    "allow_mutations": False,
                    "authorization_note": "Crawl E2E",
                },
            ).json()["data"]["id"]

            # 2) Explicit confirmation required
            denied = client.post(
                f"/api/v1/projects/{pid}/browser/crawl",
                headers=hdr,
                json={"environment_id": env_id, "scope_confirmed": False},
            )
            assert denied.status_code == 400

            # 3) Launch live session -> auto-logs in via idle pump -> crawl directly from session_id!
            s_id = client.post(
                f"/api/v1/projects/{pid}/browser/sessions",
                headers=hdr,
                json={
                    "environment_id": env_id,
                    "scope_confirmed": True,
                    "launch_live": True,
                    "headless": True,
                    "start_url": f"{base_url}/app/login",
                },
            ).json()["data"]["id"]
            time.sleep(1.5)
            # Refresh current_url via status before crawl
            st_api = client.get(
                f"/api/v1/projects/{pid}/browser/sessions/{s_id}/status", headers=hdr
            ).json()["data"]
            assert "/app/dashboard" in st_api["route"]

            crawl_resp = client.post(
                f"/api/v1/projects/{pid}/browser/crawl",
                headers=hdr,
                json={
                    "environment_id": env_id,
                    "session_id": s_id,
                    "max_pages": 5,
                    "reuse_auth_state": True,
                    "scope_confirmed": True,
                },
            )
            assert crawl_resp.status_code == 200, crawl_resp.text
            cd = crawl_resp.json()["data"]
            assert cd["pages_visited"] == 3, f"Expected 3 pages, got {cd}"
            assert "/app/dashboard" in hits and "/app/users" in hits and "/app/settings" in hits
            assert "/app/logout" not in hits
            assert "/app/users/delete/1" not in hits
            assert cd["total_findings_created"] >= 3  # typo + broken img + clipped div
            assert cd["skipped_links_count"] >= 3

            # All findings enter review queue as NEW (never auto-confirmed!)
            fnds = client.get(f"/api/v1/projects/{pid}/findings", headers=hdr).json()["data"]
            assert all(f["status"] == "NEW" for f in fnds)
            rule_ids = {f["rule_id"] for f in fnds}
            assert "text.possible_typo" in rule_ids
            assert "layout.broken_image" in rule_ids
            assert "layout.clipped_content" in rule_ids

            # Zero cookie secret persisted in SQLite DB
            assert SESS_TOK.encode("utf-8") not in db_path.read_bytes()

            # 4) Verify recover_interrupted_sessions marks stale 'active' row as 'interrupted'
            # (Live session s_id was already cleanly closed to enforce single-browser NFR-03!)
            with get_session_factory()() as db:
                row_live = db.get(BrowserSession, s_id)
                assert row_live is not None and row_live.state == "stopped"
                stale = BrowserSession(
                    project_id=pid,
                    environment_id=env_id,
                    mode="guided_headed",
                    state="active",
                    scope_origin=base_url,
                )
                db.add(stale)
                db.commit()
                stale_id = stale.id
                assert recover_interrupted_sessions(db) == 1
                row = db.get(BrowserSession, stale_id)
                assert row is not None and row.state == "interrupted"
    finally:
        auth_state_store.clear_all()
        get_engine().dispose()
