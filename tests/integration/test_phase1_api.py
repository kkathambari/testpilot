"""Integration tests verifying Foundation + Phase 1 acceptance criteria (AT-01..AT-03, FR-101..110)."""

from __future__ import annotations

import io
from datetime import timedelta

import pytest
from alembic import command
from alembic.config import Config
from app.config import Settings
from app.db.models import Job
from app.db.session import get_session_factory
from app.domain.enums import JobState
from app.domain.time_utils import utc_now
from app.jobs.queue import recover_interrupted_jobs
from fastapi.testclient import TestClient
from openpyxl import load_workbook


@pytest.mark.integration
def test_auth_and_health_endpoints(client: TestClient, auth_headers: dict[str, str]) -> None:
    # Public liveness has minimal payload only
    live = client.get("/healthz")
    assert live.status_code == 200
    assert live.json() == {"status": "ok"}

    # Private endpoints reject missing/bad token
    assert client.get("/api/v1/projects").status_code == 401
    assert (
        client.get("/api/v1/projects", headers={"Authorization": "Bearer wrong"}).status_code == 401
    )

    # Authenticated health reports DB integrity & migration
    health = client.get("/api/v1/health", headers=auth_headers)
    assert health.status_code == 200
    data = health.json()["data"]
    assert data["db_integrity_ok"] is True
    assert data["db_migration"] != "untracked"
    assert data["capabilities"]["telemetry_enabled"] is False
    assert data["capabilities"]["production_allowed"] is False


@pytest.mark.integration
def test_at01_project_isolation_and_lifecycle(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    p_a = client.post(
        "/api/v1/projects",
        headers=auth_headers,
        json={"name": "Alpha QA", "key": "ALPHA", "scope_acknowledged": True},
    ).json()["data"]
    p_b = client.post(
        "/api/v1/projects",
        headers=auth_headers,
        json={"name": "Beta QA", "key": "BETA"},
    ).json()["data"]

    req_a = client.post(
        f"/api/v1/projects/{p_a['id']}/requirements",
        headers=auth_headers,
        json={"title": "Alpha Login", "content": "Users log in with email."},
    ).json()["data"]

    # Cross-project query must not expose Alpha's requirement inside Beta
    beta_reqs = client.get(
        f"/api/v1/projects/{p_b['id']}/requirements", headers=auth_headers
    ).json()["data"]
    assert beta_reqs == []
    cross_patch = client.patch(
        f"/api/v1/projects/{p_b['id']}/requirements/{req_a['id']}",
        headers=auth_headers,
        json={"expected_version": 1, "title": "Hijacked"},
    )
    assert cross_patch.status_code == 404

    # Optimistic concurrency conflict (409)
    bad_ver = client.patch(
        f"/api/v1/projects/{p_a['id']}",
        headers=auth_headers,
        json={"expected_version": 99, "name": "Stale"},
    )
    assert bad_ver.status_code == 409

    # Safe delete requires confirmation token from preview
    assert (
        client.delete(
            f"/api/v1/projects/{p_b['id']}",
            headers=auth_headers,
            params={"confirmation_token": "wrongtoken123"},
        ).status_code
        == 422
    )
    preview = client.get(
        f"/api/v1/projects/{p_b['id']}/delete-preview", headers=auth_headers
    ).json()["data"]
    deleted = client.delete(
        f"/api/v1/projects/{p_b['id']}",
        headers=auth_headers,
        params={"confirmation_token": preview["confirmation_token"]},
    )
    assert deleted.status_code == 200


@pytest.mark.integration
def test_at02_and_at03_end_to_end_phase1_flow(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    proj = client.post(
        "/api/v1/projects",
        headers=auth_headers,
        json={"name": "Sample Shop QA", "key": "SHOP", "scope_acknowledged": True},
    ).json()["data"]
    pid = proj["id"]

    # Upload valid Markdown requirement
    src = client.post(
        f"/api/v1/projects/{pid}/sources/upload",
        headers=auth_headers,
        files={
            "file": (
                "login.md",
                b"# Login\nPassword length 8-64 chars.\nLockout unspecified.",
                "text/markdown",
            )
        },
    )
    assert src.status_code == 201
    src_id = src.json()["data"]["id"]

    # AI analyze job
    ana_resp = client.post(
        f"/api/v1/projects/{pid}/ai/analyze",
        headers=auth_headers,
        json={"source_ids": [src_id], "focus": "validation"},
    )
    assert ana_resp.status_code == 202
    ana_job = client.get(
        f"/api/v1/jobs/{ana_resp.json()['data']['job_id']}", headers=auth_headers
    ).json()["data"]
    assert ana_job["state"] == "succeeded"
    assert src_id in ana_job["output"]["cited_source_ids"]

    # Save requirement
    req = client.post(
        f"/api/v1/projects/{pid}/requirements",
        headers=auth_headers,
        json={
            "title": "Password policy",
            "content": "Passwords must be 8 to 64 characters with one letter and one digit.",
            "source_document_id": src_id,
            "questions": ["Is lockout duration defined?"],
        },
    ).json()["data"]

    # Generate 3 test case drafts
    gen_resp = client.post(
        f"/api/v1/projects/{pid}/ai/test-cases",
        headers=auth_headers,
        json={
            "requirement_revision_ids": [req["current_revision_id"]],
            "types": ["positive", "negative", "boundary"],
            "max_cases": 3,
        },
    )
    assert gen_resp.status_code == 202
    gen_job = client.get(
        f"/api/v1/jobs/{gen_resp.json()['data']['job_id']}", headers=auth_headers
    ).json()["data"]
    assert gen_job["state"] == "succeeded"
    draft_ids = gen_job["output"]["draft_case_ids"]
    assert len(draft_ids) == 3

    # Approve first, discard second, leave third draft
    c0 = client.get(f"/api/v1/projects/{pid}/cases/{draft_ids[0]}", headers=auth_headers).json()[
        "data"
    ]
    c1 = client.get(f"/api/v1/projects/{pid}/cases/{draft_ids[1]}", headers=auth_headers).json()[
        "data"
    ]
    assert (
        client.post(
            f"/api/v1/projects/{pid}/cases/{c0['id']}/approve",
            headers=auth_headers,
            json={"expected_version": c0["version"], "confirm_duplicate": True},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/projects/{pid}/cases/{c1['id']}/discard",
            headers=auth_headers,
            json={"expected_version": c1["version"]},
        ).status_code
        == 200
    )

    # Manual case with formula-like text to verify formula-injection protection (FR-107)
    formula_case = client.post(
        f"/api/v1/projects/{pid}/cases",
        headers=auth_headers,
        json={
            "title": "=cmd|' /C calc'!A0 formula guard test",
            "case_type": "validation",
            "priority": "P1",
            "steps": [{"action": "+SUM(1,2)", "expected": "@ALERT(1)"}],
            "as_draft": True,
            "confirm_duplicate": True,
        },
    ).json()["data"]
    client.post(
        f"/api/v1/projects/{pid}/cases/{formula_case['id']}/approve",
        headers=auth_headers,
        json={"expected_version": formula_case["version"], "confirm_duplicate": True},
    )

    # Draft bug with missing actual -> must remain Unknown (FR-106)
    bug_resp = client.post(
        f"/api/v1/projects/{pid}/ai/bug-draft",
        headers=auth_headers,
        json={
            "notes": "Submit button gave unexpected error banner",
            "expected": "Success",
            "actual": "",
        },
    )
    assert bug_resp.status_code == 202
    bug_job = client.get(
        f"/api/v1/jobs/{bug_resp.json()['data']['job_id']}", headers=auth_headers
    ).json()["data"]
    assert bug_job["state"] == "succeeded"
    bug = client.get(
        f"/api/v1/projects/{pid}/bugs/{bug_job['output']['bug_id']}", headers=auth_headers
    ).json()["data"]
    assert "Unknown" in bug["actual"]
    assert "actual" in bug["missing_fields"]

    # Export approved cases as XLSX and CSV; confirm BOM and formula escaping
    xlsx_rec = client.post(
        f"/api/v1/projects/{pid}/exports",
        headers=auth_headers,
        json={"export_type": "cases", "format": "xlsx", "scope": "approved"},
    ).json()["data"]
    xlsx_bytes = client.get(
        f"/api/v1/projects/{pid}/exports/{xlsx_rec['id']}/content", headers=auth_headers
    ).content
    wb = load_workbook(io.BytesIO(xlsx_bytes))
    assert wb.sheetnames == ["Cases", "Steps"]
    titles = [row[4] for row in wb["Cases"].iter_rows(min_row=2, values_only=True)]
    assert any(str(t).startswith("'=") for t in titles)

    csv_rec = client.post(
        f"/api/v1/projects/{pid}/exports",
        headers=auth_headers,
        json={"export_type": "cases", "format": "csv", "scope": "approved"},
    ).json()["data"]
    csv_bytes = client.get(
        f"/api/v1/projects/{pid}/exports/{csv_rec['id']}/content", headers=auth_headers
    ).content
    assert csv_bytes.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM
    assert b"'=cmd" in csv_bytes

    # Read-only mentor chat references project IDs (FR-108)
    chat = client.post(
        f"/api/v1/projects/{pid}/chats", headers=auth_headers, json={"title": "Mentor"}
    ).json()["data"]
    msg_resp = client.post(
        f"/api/v1/projects/{pid}/chats/{chat['id']}/messages",
        headers=auth_headers,
        json={"question": "What coverage do we have?"},
    )
    assert msg_resp.status_code == 202
    messages = client.get(
        f"/api/v1/projects/{pid}/chats/{chat['id']}/messages", headers=auth_headers
    ).json()["data"]
    assert len(messages) == 2
    assert req["display_id"] in messages[1]["source_refs"]

    # Dashboard metrics reflect exact counts (FR-110)
    metrics = client.get(f"/api/v1/projects/{pid}/metrics", headers=auth_headers).json()["data"]
    assert metrics["counts"]["test_cases_approved"] == 2
    assert metrics["counts"]["test_cases_draft"] == 1
    assert metrics["counts"]["bugs_total"] == 1

    # Phase 3 / 4 endpoints remain visibly gated
    assert (
        client.post(f"/api/v1/projects/{pid}/automation/runs", headers=auth_headers).status_code
        == 503
    )
    assert (
        client.post(f"/api/v1/projects/{pid}/explorations", headers=auth_headers).status_code == 503
    )


@pytest.mark.integration
def test_recover_interrupted_jobs(temp_settings: Settings) -> None:
    del temp_settings
    with get_session_factory()() as session:
        stale = Job(
            project_id=None,
            kind="generate_cases",
            state=JobState.RUNNING.value,
            heartbeat_at=utc_now() - timedelta(minutes=20),
        )
        session.add(stale)
        session.commit()
        stale_id = stale.id

        recovered = recover_interrupted_jobs(session, lease_seconds=60)
        assert recovered == 1
        refreshed = session.get(Job, stale_id)
        assert refreshed is not None
        assert refreshed.state == JobState.INTERRUPTED.value


@pytest.mark.integration
def test_alembic_roundtrip_migration(tmp_path) -> None:
    db_path = tmp_path / "mig_test.db"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
