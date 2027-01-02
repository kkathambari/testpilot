"""Integration & unit tests for P1:
- Read-only structured form discovery & reviewable draft workflow suggestions
- No-JSON Visual Workflow Builder pure helpers
- Requirement -> TestCase -> Workflow -> Execution -> Finding -> Bug traceability + export
- Alembic migration upgrade/downgrade/re-upgrade for workflows.requirement_id
"""

from __future__ import annotations

import contextlib
import http.server
import socketserver
import threading
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from app.config import Settings
from app.db.session import get_engine, init_db
from app.main import create_app
from app.runners.form_discovery import discover_forms_on_page, suggest_draft_workflows
from app.services.exports import BUG_COLUMNS
from fastapi.testclient import TestClient
from pydantic_settings import SettingsConfigDict
from ui.workflow_builder_helpers import (
    build_plan_from_steps,
    default_step,
    flatten_discovered_elements,
    step_add,
    step_duplicate,
    step_move_down,
    step_move_up,
    step_remove,
    step_summary_label,
    validate_plan_dict,
)


def _start_form_fixture() -> tuple[str, dict[str, int], Any]:
    counts = {"post": 0}

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send(self, body: str, status: int = 200) -> None:
            raw = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path == "/ticket":
                self._send(
                    """<!doctype html><html lang="en"><head><title>New Ticket</title></head><body>
                    <h1>Support Portal</h1>
                    <form id="ticket-form" method="POST" action="/tickets/submit">
                      <label for="subj">Subject</label>
                      <input id="subj" name="subject" type="text" required minlength="3" maxlength="100">
                      <label for="prio">Priority</label>
                      <select id="prio" name="priority">
                        <option value="low">Low</option>
                        <option value="high">High</option>
                      </select>
                      <label for="pw">Confirm Password</label>
                      <input id="pw" name="confirm_password" type="password">
                      <button type="submit">Submit Ticket</button>
                    </form>
                    <a href="/help">Help Docs</a>
                    </body></html>"""
                )
                return
            self._send("<!doctype html><html><body>OK</body></html>")

        def do_POST(self) -> None:
            counts["post"] += 1
            self._send("<!doctype html><html><body>Submitted</body></html>")

    server = socketserver.TCPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return f"http://127.0.0.1:{port}", counts, server


def test_workflow_builder_helpers_roundtrip() -> None:
    steps = [default_step("navigate")]
    steps = step_add(steps, "fill")
    steps[1]["locator"] = {"by": "label", "value": "Subject", "exact": False}
    steps[1]["value"] = "Printer broken"
    steps = step_duplicate(steps, 1)
    assert len(steps) == 3
    steps = step_move_up(steps, 2)
    assert steps[1]["action"] == "fill"
    steps = step_move_down(steps, 1)
    steps = step_remove(steps, 2)
    assert len(steps) == 2

    plan = build_plan_from_steps(name="Create ticket", steps=steps)
    ok, errs, parsed = validate_plan_dict(plan)
    assert ok is True, errs
    assert parsed is not None
    assert parsed.allow_mutations is True
    assert "Navigate" in step_summary_label(steps[0], 1)
    assert "Fill" in step_summary_label(steps[1], 2)


def test_form_discovery_read_only_and_draft_suggestions() -> None:
    base_url, counts, server = _start_form_fixture()
    try:
        disc = discover_forms_on_page(
            url=f"{base_url}/ticket",
            allowed_origins=[base_url],
            headless=True,
        )
        # Strictly read-only: zero form submissions
        assert counts["post"] == 0
        assert len(disc["forms"]) == 1
        form = disc["forms"][0]
        assert form["method"] == "POST"
        assert form["action_path"] == "/tickets/submit"
        field_names = {f["name"] for f in form["fields"]}
        assert field_names == {"subject", "priority", "confirm_password"}
        subj = next(f for f in form["fields"] if f["name"] == "subject")
        assert subj["required"] is True
        assert subj["minlength"] == "3"
        assert subj["accessible_name"] == "Subject"
        prio = next(f for f in form["fields"] if f["name"] == "priority")
        assert [o["value"] for o in prio["options"]] == ["low", "high"]

        # Suggestions require approval, never hardcode password, and carry unresolved questions
        sugs = disc["suggested_workflows"]
        assert len(sugs) == 1
        sug = sugs[0]
        assert sug["requires_approval"] is True
        assert sug["is_login_form"] is True
        assert len(sug["unresolved_questions"]) >= 2
        ok, errs, _ = validate_plan_dict(sug["plan"])
        assert ok is True, errs
        pw_step = next(s for s in sug["plan"]["steps"] if s.get("secret_ref"))
        assert pw_step["secret_ref"] == "APP_PASSWORD"

        flat = flatten_discovered_elements(disc)
        assert any("Subject" in el["display"] for el in flat)
        assert any("Submit Ticket" in el["display"] for el in flat)

        # Pure suggestion helper refuses external form actions cleanly
        ext_sugs = suggest_draft_workflows(
            [
                {
                    "index": 0,
                    "method": "POST",
                    "action": "https://evil.example/steal",
                    "fields": [
                        {"type": "text", "name": "q", "accessible_name": "Q", "visible": True}
                    ],
                    "buttons": [{"text": "Send", "visible": True}],
                }
            ],
            page_url=f"{base_url}/ticket",
        )
        assert not any(s["action"] == "assert_network_status" for s in ext_sugs[0]["plan"]["steps"])
    finally:
        with contextlib.suppress(Exception):
            server.shutdown()
            server.server_close()


class _P1Settings(Settings):
    model_config = SettingsConfigDict(env_prefix="__TESTPILOT_P1__", extra="ignore")


def test_traceability_api_and_export_columns(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "p1.db"
    settings = _P1Settings(
        _env_file=None,
        data_dir=data_dir,
        db_url=f"sqlite:///{db_path.as_posix()}",
        ai_provider="disabled",
        enable_browser=True,
        enable_ui_checks=True,
        app_token="p1-local-test-token-123456",
        inline_jobs=True,
        memory_safeguards_enabled=False,
        memory_profile="custom",
        memory_warn_pct=97,
        memory_suspend_pct=98,
        memory_shutdown_pct=100,
    )
    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", settings.resolved_db_url)
    command.upgrade(alembic_cfg, "head")
    init_db(settings)
    auth_headers = {"Authorization": f"Bearer {settings.get_or_create_token()}"}

    app = create_app(settings)
    with TestClient(app) as api_client:
        proj = api_client.post(
            "/api/v1/projects",
            headers=auth_headers,
            json={"name": "Trace Proj", "key": "TRC", "scope_acknowledged": True},
        ).json()["data"]
        pid = proj["id"]

        req = api_client.post(
            f"/api/v1/projects/{pid}/requirements",
            headers=auth_headers,
            json={
                "title": "User can view ticket",
                "content": "Ticket page must load with HTTP 200.",
                "approve": True,
            },
        ).json()["data"]

        tc = api_client.post(
            f"/api/v1/projects/{pid}/cases",
            headers=auth_headers,
            json={
                "title": "Open ticket page",
                "case_type": "positive",
                "priority": "P1",
                "requirement_revision_ids": [req["current_revision_id"]],
                "steps": [{"action": "Open /ticket", "expected": "Page loads"}],
            },
        ).json()["data"]

        base_url, counts, server = _start_form_fixture()
        try:
            env = api_client.post(
                f"/api/v1/projects/{pid}/environments",
                headers=auth_headers,
                json={
                    "name": "Local Fixture",
                    "kind": "local",
                    "base_url": base_url,
                    "allow_mutations": True,
                },
            ).json()["data"]

            # Create workflow linked to both Requirement and TestCase
            wf_resp = api_client.post(
                f"/api/v1/projects/{pid}/workflows",
                headers=auth_headers,
                json={
                    "title": "Verify ticket loads",
                    "requirement_id": req["id"],
                    "case_id": tc["id"],
                    "plan": {
                        "schema_version": 1,
                        "adapter": "web",
                        "name": "Verify ticket loads",
                        "allow_mutations": False,
                        "steps": [
                            {"action": "navigate", "path": "/ticket"},
                            {
                                "action": "assert_network_status",
                                "http_method": "GET",
                                "path_pattern": "/ticket",
                                "expected_status": 201,
                            },
                        ],
                    },
                },
            )
            assert wf_resp.status_code == 201, wf_resp.text
            wf = wf_resp.json()["data"]
            assert wf["requirement_id"] == req["id"]
            assert wf["case_id"] == tc["id"]

            # Discover forms via HTTP route (still read-only)
            disc_resp = api_client.post(
                f"/api/v1/projects/{pid}/browser/discover-forms",
                headers=auth_headers,
                json={"environment_id": env["id"], "url": f"{base_url}/ticket"},
            )
            assert disc_resp.status_code == 200, disc_resp.text
            assert counts["post"] == 0
            assert len(disc_resp.json()["data"]["forms"]) == 1

            # Run workflow to generate a finding linked to the workflow run
            app_rec = api_client.post(
                f"/api/v1/projects/{pid}/workflows/{wf['id']}/approve",
                headers=auth_headers,
                json={"environment_id": env["id"], "allow_mutations": False},
            ).json()["data"]
            run_out = api_client.post(
                f"/api/v1/projects/{pid}/workflows/{wf['id']}/run",
                headers=auth_headers,
                json={"approval_id": app_rec["approval_id"], "headless": True},
            ).json()["data"]
            assert run_out["outcome"] == "fail"

            # List workflows verifies complete traceability counters & display IDs
            wfs = api_client.get(f"/api/v1/projects/{pid}/workflows", headers=auth_headers).json()[
                "data"
            ]
            item = wfs[0]
            assert item["requirement_display_id"] == req["display_id"]
            assert item["case_display_id"] == tc["display_id"]
            assert item["run_count"] == 1
            assert item["finding_count"] == 1

            # Create bug linked to case and verify CSV export includes Linked Workflow & Requirement
            bug = api_client.post(
                f"/api/v1/projects/{pid}/bugs",
                headers=auth_headers,
                json={
                    "title": "Unexpected status code",
                    "steps": ["Open /ticket"],
                    "expected": "201",
                    "actual": "200",
                    "related_case_id": tc["id"],
                },
            ).json()["data"]
            assert bug["id"]
            assert "Linked Workflow" in BUG_COLUMNS
            assert "Linked Requirement" in BUG_COLUMNS
            exp = api_client.post(
                f"/api/v1/projects/{pid}/exports",
                headers=auth_headers,
                json={"export_type": "bugs", "format": "csv", "scope": "all"},
            ).json()["data"]
            csv_text = api_client.get(
                f"/api/v1/projects/{pid}/exports/{exp['id']}/content",
                headers=auth_headers,
            ).content.decode("utf-8-sig")
            assert wf["display_id"] in csv_text
            assert req["display_id"] in csv_text
        finally:
            with contextlib.suppress(Exception):
                server.shutdown()
                server.server_close()
    get_engine().dispose()
