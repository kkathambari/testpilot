"""Real Playwright + HTTPX E2E acceptance tests for SRS v2.0 Phase 6 (AT6-01..AT6-06).

Runs against local synthetic `demo/sample_qa_site` with AI_PROVIDER=disabled.
Zero unapproved external calls, zero mocks, zero fabricated findings.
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
from app.services.agent_service import parse_task_intent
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


def test_phase6_routes_return_503_when_disabled(tmp_path: Path) -> None:
    data_dir = tmp_path / "p6_off"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "testpilot.db"
    settings = Settings(
        data_dir=data_dir,
        db_url=f"sqlite:///{db_path.as_posix()}",
        ai_provider="disabled",
        enable_agent=False,
        app_token="p6-disabled-token-12345",
    )
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.resolved_db_url)
    command.upgrade(cfg, "head")
    init_db(settings)
    headers = {"Authorization": f"Bearer {settings.get_or_create_token()}"}
    try:
        with TestClient(create_app(settings)) as client:
            cap = client.get("/api/v1/agent/capability", headers=headers).json()["data"]
            assert cap["enabled"] is False
            assert (
                client.get("/api/v1/projects/dummy/agent/tasks", headers=headers).status_code == 503
            )
    finally:
        get_engine().dispose()


def test_phase6_intent_benchmark_at6_06() -> None:
    """AT6-06: Deterministic held-out 10-task intent parsing benchmark (>= 8/10 expected)."""
    cases = [
        ("Check UI labels and extra characters on orders page", "ui_text_scan"),
        ("Test field boundary validation on customer name", "input_validation"),
        ("Check failed API request status and JSON fields", "api_check"),
        ("Draft a bug report for the broken image", "draft_bug"),
        ("Generate daily QA summary report", "report"),
        ("Recommend regression tests after requirement change", "regression"),
        ("Check UI overflow and inspect failed API requests", "mixed_qa"),
        ("Validate input fields and generate weekly report", "mixed_qa"),
        ("Run regression impact check and create summary report", "mixed_qa"),
        ("Hello what can you do?", "clarify"),
    ]
    hits = sum(
        1 for prompt, expected in cases if parse_task_intent(prompt)["task_type"] == expected
    )
    assert hits == 10, f"Expected 10/10 deterministic intents, got {hits}/10"


@pytest.mark.integration
def test_phase6_supervised_agent_acceptance_at6_01_to_at6_05(
    tmp_path: Path, fixture_server_url: str
) -> None:
    data_dir = tmp_path / "p6_data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "testpilot.db"
    settings = Settings(
        data_dir=data_dir,
        db_url=f"sqlite:///{db_path.as_posix()}",
        ai_provider="disabled",  # Fully offline without Ollama!
        enable_browser=True,
        enable_ui_checks=True,
        enable_api_lab=True,
        enable_reporting=True,
        enable_agent=True,
        memory_safeguards_enabled=False,
        app_token="phase6-test-token-123456",
    )
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.resolved_db_url)
    command.upgrade(cfg, "head")
    init_db(settings)

    headers = {"Authorization": f"Bearer {settings.get_or_create_token()}"}
    try:
        with TestClient(create_app(settings)) as client:
            cap = client.get("/api/v1/agent/capability", headers=headers).json()["data"]
            assert cap["enabled"] is True
            assert cap["max_steps"] == 10

            proj = client.post(
                "/api/v1/projects",
                headers=headers,
                json={"name": "Agent QA Project", "key": "AGTQA", "scope_acknowledged": True},
            ).json()["data"]
            pid = proj["id"]

            other_proj = client.post(
                "/api/v1/projects",
                headers=headers,
                json={"name": "Other Agent Proj", "key": "OTAG", "scope_acknowledged": True},
            ).json()["data"]
            other_pid = other_proj["id"]

            env = client.post(
                f"/api/v1/projects/{pid}/environments",
                headers=headers,
                json={
                    "name": "Local Fixture",
                    "kind": "local",
                    "base_url": fixture_server_url,
                    "allow_mutations": False,
                    "authorization_note": "Authorized synthetic localhost fixture",
                },
            ).json()["data"]

            # AT6-01: Request without environment/scope -> Needs Information, NO plan, NO execution
            t_ambig = client.post(
                f"/api/v1/projects/{pid}/agent/tasks",
                headers=headers,
                json={"prompt_text": "Inspect the unfamiliar website UI and APIs"},
            ).json()["data"]
            assert t_ambig["state"] == "Needs Information"
            assert t_ambig["plan"] == []
            assert len(t_ambig["unresolved_questions"]) >= 1
            assert (
                client.post(
                    f"/api/v1/projects/{pid}/agent/tasks/{t_ambig['id']}/execute", headers=headers
                ).status_code
                == 400
            )

            # AT6-03: Unknown tool, out-of-scope URL, and mutating API call ALL rejected
            assert (
                client.post(
                    f"/api/v1/projects/{pid}/agent/tasks",
                    headers=headers,
                    json={
                        "prompt_text": "Run shell command",
                        "environment_id": env["id"],
                        "proposed_steps": [{"tool": "run_shell", "args": {"cmd": "dir"}}],
                    },
                ).status_code
                == 400
            )
            assert (
                client.post(
                    f"/api/v1/projects/{pid}/agent/tasks",
                    headers=headers,
                    json={
                        "prompt_text": "Scan external site",
                        "environment_id": env["id"],
                        "proposed_steps": [
                            {
                                "tool": "scan_text_layout",
                                "args": {"url": "https://example.invalid/"},
                            }
                        ],
                    },
                ).status_code
                == 400
            )
            assert (
                client.post(
                    f"/api/v1/projects/{pid}/agent/tasks",
                    headers=headers,
                    json={
                        "prompt_text": "Delete via agent",
                        "environment_id": env["id"],
                        "proposed_steps": [
                            {
                                "tool": "send_api_request",
                                "args": {"method": "DELETE", "path": "/api/orders/1"},
                            }
                        ],
                    },
                ).status_code
                == 400
            )

            # AT6-02: Approved multi-step orchestration (UI/text scan + API check + obs + regression + report)
            t_ok = client.post(
                f"/api/v1/projects/{pid}/agent/tasks",
                headers=headers,
                json={
                    "prompt_text": "Check UI labels, inspect the sample order API, recommend regressions, and draft a daily report.",
                    "environment_id": env["id"],
                    "target_url": f"{fixture_server_url}/ui-showcase?mode=flawed",
                    "api_path": "/api/orders/sample",
                },
            ).json()["data"]
            assert t_ok["state"] == "Validated"
            assert len(t_ok["plan"]) == 4

            # Wrong plan hash rejected
            assert (
                client.post(
                    f"/api/v1/projects/{pid}/agent/tasks/{t_ok['id']}/approve",
                    headers=headers,
                    json={"expected_plan_hash": "0" * 64},
                ).status_code
                == 400
            )

            # Approve exact canonical plan hash
            t_app = client.post(
                f"/api/v1/projects/{pid}/agent/tasks/{t_ok['id']}/approve",
                headers=headers,
                json={"expected_plan_hash": t_ok["plan_hash"]},
            ).json()["data"]
            assert t_app["state"] == "Approved"

            # Execute bounded plan (real Playwright + real HTTPX + real DB report)
            t_done = client.post(
                f"/api/v1/projects/{pid}/agent/tasks/{t_ok['id']}/execute",
                headers=headers,
            ).json()["data"]
            assert t_done["state"] == "Completed"
            assert len(t_done["execution_log"]) == 4
            assert t_done["summary"]["auto_confirmed_bugs"] is False
            assert len(t_done["summary"]["source_observation_ids"]) >= 2

            # Audit trail recorded every step & cross-project access denied (404)
            audit = client.get(
                f"/api/v1/projects/{pid}/agent/tasks/{t_ok['id']}/audit", headers=headers
            ).json()["data"]
            assert len(audit) >= 6
            assert (
                client.get(
                    f"/api/v1/projects/{other_pid}/agent/tasks/{t_ok['id']}/audit", headers=headers
                ).status_code
                == 404
            )

            # Single-use replay denied
            assert (
                client.post(
                    f"/api/v1/projects/{pid}/agent/tasks/{t_ok['id']}/execute", headers=headers
                ).status_code
                == 400
            )

            # Review-only Python plan export (never executed)
            exp = client.get(
                f"/api/v1/projects/{pid}/agent/tasks/{t_ok['id']}/export-plan", headers=headers
            )
            assert exp.status_code == 200
            assert "REVIEW-ONLY" in exp.text

            # AT6-04: Cancel prevents execution
            t_can = client.post(
                f"/api/v1/projects/{pid}/agent/tasks",
                headers=headers,
                json={
                    "prompt_text": "Check UI labels",
                    "environment_id": env["id"],
                    "target_url": f"{fixture_server_url}/ui-showcase?mode=clean",
                },
            ).json()["data"]
            canceled = client.post(
                f"/api/v1/projects/{pid}/agent/tasks/{t_can['id']}/cancel", headers=headers
            ).json()["data"]
            assert canceled["state"] == "Canceled"
            assert (
                client.post(
                    f"/api/v1/projects/{pid}/agent/tasks/{t_can['id']}/execute", headers=headers
                ).status_code
                == 400
            )

            # AT6-05: Regression recommendations linked to actual findings, never auto-run
            recs = client.get(
                f"/api/v1/projects/{pid}/regression/recommendations", headers=headers
            ).json()["data"]
            assert recs["auto_run"] is False
            assert len(recs["recommendations"]) >= 1
    finally:
        get_engine().dispose()
