"""Integration & unit tests for P0 functional testing upgrades:
- Auto-Explore accessibility rule integration (read-only)
- Extended ActionPlan v2 actions (reload, press, clear, assert_not_text, assert_not_visible,
  assert_network_status, extract_text + in-memory {{vars.NAME}})
- Rich failed-assertion evidence in execute_approved_workflow()
"""

from __future__ import annotations

import contextlib
import http.server
import socketserver
import threading
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from app.config import Settings
from app.db.base import Base
from app.db.models import Finding
from app.db.session import build_engine
from app.runners.browser import run_workflow_plan
from app.runners.contracts import ActionPlan, export_playwright_python
from app.services.browser_service import (
    approve_workflow_revision,
    create_workflow,
    execute_approved_workflow,
)
from app.services.projects import create_environment, create_project
from app.services.site_crawl_service import run_supervised_site_crawl
from pydantic import ValidationError as PydanticValidationError
from pydantic_settings import SettingsConfigDict


class _NoMemSettings(Settings):
    model_config = SettingsConfigDict(env_prefix="__TESTPILOT_P0__", extra="ignore")


def _make_settings(tmp_path: Path) -> Settings:
    return _NoMemSettings(
        _env_file=None,
        data_dir=tmp_path / "data",
        db_url=f"sqlite:///{(tmp_path / 'p0.db').as_posix()}",
        ai_provider="disabled",
        enable_browser=True,
        enable_ui_checks=True,
        memory_safeguards_enabled=False,
        memory_profile="custom",
        memory_warn_pct=97,
        memory_suspend_pct=98,
        memory_shutdown_pct=100,
    )


class _P0FixtureState:
    orders: list[dict[str, str]]
    post_count: int

    def __init__(self) -> None:
        self.orders = []
        self.post_count = 0


def _start_p0_fixture() -> tuple[str, _P0FixtureState, Any]:
    state = _P0FixtureState()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_html(self, body: str, status: int = 200) -> None:
            raw = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path == "/":
                self._send_html(
                    """<html><head><title>P0 Home</title></head><body>
                    <h1>P0 Fixture</h1>
                    <img src="/missing.png">
                    <form method="POST" action="/items/create">
                      <input type="text" name="unlabeled_field">
                      <input type="text" id="item_name" name="item_name" aria-label="Item name" value="Old">
                      <button type="submit">Create Item</button>
                    </form>
                    <p><a href="/items">Items</a></p>
                    <p><a href="/secret-token">Token Page</a></p>
                    <p><a href="/broken-404">Broken</a></p>
                    <div id="hidden-banner" style="display:none">Hidden</div>
                    <div id="visible-banner">Live Status OK</div>
                    </body></html>"""
                )
                return
            if parsed.path == "/items":
                rows = "".join(
                    f"<li><span class='ref'>{o['ref']}</span> {o['name']}</li>"
                    for o in state.orders
                )
                self._send_html(
                    f"""<!doctype html><html lang="en"><head><title>Items</title></head><body>
                    <h1>Items List</h1>
                    <ul id="items">{rows}</ul>
                    <div id="lookup-box"></div>
                    <form method="GET" action="/search">
                      <label for="q">Search</label>
                      <input id="q" name="q" type="text">
                      <button type="submit">Go</button>
                    </form>
                    <p id="status-msg">Ready</p>
                    </body></html>"""
                )
                return
            if parsed.path == "/search":
                q = (parse_qs(parsed.query).get("q") or [""])[0]
                match_html = (
                    f"<p id='search-result'>Found: {q}</p>"
                    if any(
                        q.lower() in o["ref"].lower() or q.lower() in o["name"].lower()
                        for o in state.orders
                    )
                    else "<p id='search-result'>No matches found</p>"
                )
                self._send_html(
                    f"""<!doctype html><html lang="en"><head><title>Search</title></head><body>
                    <h1>Search</h1>{match_html}
                    </body></html>"""
                )
                return
            if parsed.path == "/secret-token":
                self._send_html(
                    """<!doctype html><html lang="en"><body>
                    <div id="tok">eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc123def456</div>
                    </body></html>"""
                )
                return
            if parsed.path == "/broken-404":
                self._send_html(
                    "<html><body><div id='err'>Not Found</div></body></html>", status=404
                )
                return
            if parsed.path == "/missing.png":
                self.send_response(404)
                self.end_headers()
                return
            self._send_html("<html><body>Not found</body></html>", status=404)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            length = int(self.headers.get("Content-Length") or "0")
            body = self.rfile.read(length).decode("utf-8", errors="ignore")
            params = parse_qs(body)
            if parsed.path == "/items/create":
                state.post_count += 1
                name = (params.get("item_name") or ["unnamed"])[0]
                ref = f"ITM-{1000 + state.post_count}"
                state.orders.append({"ref": ref, "name": name})
                self._send_html(
                    f"""<!doctype html><html lang="en"><head><title>Created</title></head><body>
                    <p id="created-msg">Created order {ref} for {name}</p>
                    <a href="/items">View Items</a>
                    </body></html>""",
                    status=201,
                )
                return
            self._send_html("<html><body>Unknown POST</body></html>", status=404)

    server = socketserver.TCPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return f"http://127.0.0.1:{port}", state, server


# ---- Unit contract tests ----


def test_action_plan_v2_validation_and_export() -> None:
    plan = ActionPlan.model_validate(
        {
            "name": "v2 actions",
            "allow_mutations": True,
            "steps": [
                {"action": "navigate", "path": "/items"},
                {"action": "clear", "locator": {"by": "label", "value": "Search"}},
                {"action": "fill", "locator": {"by": "label", "value": "Search"}, "value": "abc"},
                {
                    "action": "press",
                    "locator": {"by": "label", "value": "Search"},
                    "value": "Enter",
                },
                {"action": "reload"},
                {
                    "action": "extract_text",
                    "locator": {"by": "css", "value": "#id"},
                    "var_name": "order_ref",
                    "regex": r"(ITM-\d+)",
                },
                {
                    "action": "assert_network_status",
                    "http_method": "POST",
                    "path_pattern": "/items/create",
                    "expected_status": 201,
                },
                {
                    "action": "assert_not_text",
                    "locator": {"by": "css", "value": "body"},
                    "expected": "Error",
                },
                {
                    "action": "assert_not_visible",
                    "locator": {"by": "css", "value": "#hidden"},
                },
            ],
        }
    )
    assert plan.has_mutating_steps() is True
    py = export_playwright_python(plan)
    assert "vars_store: dict[str, str] = {}" in py
    assert ".clear()" in py
    assert ".press('Enter')" in py
    assert "page.reload" in py
    assert "not_to_contain_text" in py
    assert "to_be_hidden()" in py
    assert "POST matching '/items/create' returned HTTP 201" in py


@pytest.mark.parametrize(
    "bad_step",
    [
        {"action": "press", "value": "Control+Shift+I"},
        {
            "action": "extract_text",
            "locator": {"by": "css", "value": "#a"},
            "var_name": "api_token",
        },
        {"action": "extract_text", "locator": {"by": "css", "value": "#a"}, "var_name": "password"},
        {"action": "extract_text", "locator": {"by": "css", "value": "#a"}, "var_name": "1bad"},
        {
            "action": "extract_text",
            "locator": {"by": "css", "value": "#a"},
            "var_name": "ok_name",
            "regex": "[unclosed",
        },
        {"action": "assert_network_status", "http_method": "POST", "path_pattern": "/a"},
        {"action": "assert_network_status", "expected_status": 200, "path_pattern": "/a"},
        {"action": "assert_network_status", "http_method": "GET", "expected_status": 200},
        {"action": "assert_not_text", "locator": {"by": "css", "value": "body"}},
    ],
)
def test_action_plan_v2_rejects_unsafe_or_incomplete_steps(bad_step: dict[str, Any]) -> None:
    with pytest.raises(PydanticValidationError):
        ActionPlan.model_validate({"name": "bad", "steps": [bad_step]})


# ---- Live Playwright E2E tests ----


def test_p0_actions_e2e_extraction_network_and_negative_assertions() -> None:
    base_url, state, server = _start_p0_fixture()
    try:
        # 1. Full workflow: clear -> fill -> click -> assert_network_status -> extract_text -> navigate -> reload -> press Enter search with {{vars.order_ref}}
        plan = ActionPlan.model_validate(
            {
                "name": "Create extract reload search",
                "allow_mutations": True,
                "steps": [
                    {"action": "navigate", "path": "/"},
                    {
                        "action": "assert_not_visible",
                        "locator": {"by": "css", "value": "#hidden-banner"},
                    },
                    {"action": "clear", "locator": {"by": "label", "value": "Item name"}},
                    {
                        "action": "fill",
                        "locator": {"by": "label", "value": "Item name"},
                        "value": "Widget Alpha",
                    },
                    {
                        "action": "click",
                        "locator": {"by": "role", "role": "button", "value": "Create Item"},
                    },
                    {
                        "action": "assert_network_status",
                        "http_method": "POST",
                        "path_pattern": "/items/create",
                        "expected_status": 201,
                    },
                    {
                        "action": "extract_text",
                        "locator": {"by": "css", "value": "#created-msg"},
                        "var_name": "order_ref",
                        "regex": r"(ITM-\d+)",
                    },
                    {"action": "navigate", "path": "/items"},
                    {"action": "reload"},
                    {
                        "action": "assert_text",
                        "locator": {"by": "css", "value": "#items"},
                        "expected": "{{vars.order_ref}}",
                    },
                    {
                        "action": "assert_not_text",
                        "locator": {"by": "css", "value": "#items"},
                        "expected": "No items exist",
                    },
                    {
                        "action": "fill",
                        "locator": {"by": "label", "value": "Search"},
                        "value": "{{vars.order_ref}}",
                    },
                    {
                        "action": "press",
                        "locator": {"by": "label", "value": "Search"},
                        "value": "Enter",
                    },
                    {
                        "action": "assert_text",
                        "locator": {"by": "css", "value": "#search-result"},
                        "expected": "Found: {{vars.order_ref}}",
                    },
                ],
            }
        )
        res = run_workflow_plan(
            plan,
            base_origin=base_url,
            allowed_origins=[base_url],
            headless=True,
        )
        assert res.outcome == "pass", res.summary
        assert state.post_count == 1
        assert all(sr.current_url and sr.timestamp_utc for sr in res.step_results)
        net_step = [sr for sr in res.step_results if sr.action == "assert_network_status"][0]
        assert net_step.network_meta is not None
        assert net_step.network_meta["actual_status"] == 201

        # 2. assert_not_text MUST block (NOT pass!) when page fails with HTTP 404
        plan_404 = ActionPlan.model_validate(
            {
                "name": "Negative text on 404",
                "steps": [
                    {"action": "navigate", "path": "/broken-404"},
                    {
                        "action": "assert_not_text",
                        "locator": {"by": "css", "value": "body"},
                        "expected": "Success",
                    },
                ],
            }
        )
        res_404 = run_workflow_plan(
            plan_404,
            base_origin=base_url,
            allowed_origins=[base_url],
            headless=True,
        )
        assert res_404.outcome == "blocked"
        assert res_404.step_results[-1].error_category == "network"

        # 3. extract_text MUST refuse JWT-like values
        plan_secret = ActionPlan.model_validate(
            {
                "name": "Secret extract blocked",
                "steps": [
                    {"action": "navigate", "path": "/secret-token"},
                    {
                        "action": "extract_text",
                        "locator": {"by": "css", "value": "#tok"},
                        "var_name": "captured_val",
                    },
                ],
            }
        )
        res_sec = run_workflow_plan(
            plan_secret,
            base_origin=base_url,
            allowed_origins=[base_url],
            headless=True,
        )
        assert res_sec.outcome == "blocked"
        assert "credential/token" in res_sec.summary
    finally:
        with contextlib.suppress(Exception):
            server.shutdown()
            server.server_close()


def test_p0_auto_explore_a11y_and_rich_failure_evidence(tmp_path: Path) -> None:
    base_url, state, server = _start_p0_fixture()
    settings = _make_settings(tmp_path)
    engine = build_engine(settings.resolved_db_url)
    Base.metadata.create_all(engine)
    from sqlalchemy.orm import sessionmaker

    SessionLocal = sessionmaker(bind=engine)
    try:
        with SessionLocal() as db:
            proj = create_project(db, name="P0 Test", key="P0")
            env = create_environment(
                db,
                proj.id,
                name="Local",
                kind="local",
                base_url=base_url,
                allow_mutations=True,
            )

            # Auto-Explore stays read-only (post_count remains 0) and logs a11y findings
            crawl = run_supervised_site_crawl(
                db,
                settings,
                proj.id,
                environment_id=env.id,
                start_url=base_url + "/",
                max_pages=4,
                reuse_auth_state=False,
                scope_confirmed=True,
            )
            assert state.post_count == 0
            assert crawl["pages_visited"] >= 1
            assert "a11y_disclaimer" in crawl
            findings = db.query(Finding).filter(Finding.project_id == proj.id).all()
            rule_ids = {f.rule_id for f in findings}
            assert "a11y.missing_lang" in rule_ids
            assert "a11y.img_missing_alt" in rule_ids
            assert "a11y.missing_label" in rule_ids
            missing_lbl = [f for f in findings if f.rule_id == "a11y.missing_label"][0]
            assert missing_lbl.category == "accessibility_finding"

            # Rich failed-assertion evidence via execute_approved_workflow
            wf, rev = create_workflow(
                db,
                proj.id,
                title="Network status mismatch",
                plan_dict={
                    "name": "Network status mismatch",
                    "allow_mutations": False,
                    "steps": [
                        {"action": "navigate", "path": "/items"},
                        {
                            "action": "assert_network_status",
                            "http_method": "GET",
                            "path_pattern": "/items",
                            "expected_status": 201,
                        },
                    ],
                },
            )
            approval = approve_workflow_revision(
                db,
                settings,
                proj.id,
                wf.id,
                environment_id=env.id,
                approver_label="tester",
            )
            run_out = execute_approved_workflow(
                db,
                settings,
                proj.id,
                wf.id,
                approval_id=approval.id,
                headless=True,
            )
            assert run_out["outcome"] == "fail"
            wf_fnd = (
                db.query(Finding)
                .filter(Finding.project_id == proj.id, Finding.rule_id == "workflow.assertion")
                .one()
            )
            assert wf_fnd.evidence_key is not None
            assert "Network:" in wf_fnd.actual
            assert "TimestampUTC:" in wf_fnd.actual
            assert f"Workflow: {wf.display_id}" in wf_fnd.actual
            assert "FailedStep: #2 (assert_network_status)" in wf_fnd.actual
            assert wf_fnd.expected == "GET /items -> HTTP 201"
            assert len(wf_fnd.repro_steps_json) == 2
            assert run_out["steps"][-1]["network_meta"]["actual_status"] == 200
            _ = rev
    finally:
        engine.dispose()
        with contextlib.suppress(Exception):
            server.shutdown()
            server.server_close()
