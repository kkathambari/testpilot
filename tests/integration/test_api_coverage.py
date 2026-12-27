"""Integration tests exercising remaining API routes, error paths, and edge cases."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.mark.integration
def test_settings_modules_envs_builds_and_projects_routes(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    # Settings GET/PATCH
    s = client.get("/api/v1/settings", headers=auth_headers)
    assert s.status_code == 200
    s_upd = client.patch(
        "/api/v1/settings",
        headers=auth_headers,
        json={
            "ollama_model": "qwen3:4b-instruct-2507-q4_K_M",
            "ai_case_batch": 4,
            "app_timezone": "UTC",
        },
    )
    assert s_upd.status_code == 200
    assert s_upd.json()["data"]["ai_case_batch"] == 4
    assert (
        client.patch(
            "/api/v1/settings", headers=auth_headers, json={"app_timezone": "Invalid/Zone"}
        ).status_code
        == 422
    )
    assert (
        client.patch(
            "/api/v1/settings", headers=auth_headers, json={"ollama_model": "  "}
        ).status_code
        == 422
    )

    # Project create, list, get, update, archive
    p = client.post(
        "/api/v1/projects",
        headers=auth_headers,
        json={"name": "Main QA", "key": "MAIN", "description": "Initial"},
    ).json()["data"]
    pid = p["id"]
    assert (
        client.post(
            "/api/v1/projects", headers=auth_headers, json={"name": "Dup", "key": "MAIN"}
        ).status_code
        == 409
    )
    assert (
        client.get("/api/v1/projects", headers=auth_headers, params={"search": "Main"}).status_code
        == 200
    )
    assert client.get(f"/api/v1/projects/{pid}", headers=auth_headers).status_code == 200
    upd = client.patch(
        f"/api/v1/projects/{pid}",
        headers=auth_headers,
        json={"expected_version": 1, "name": "Main QA v2", "scope_acknowledged": True},
    )
    assert upd.status_code == 200

    # Modules hierarchy + cycle check + conflict
    m1 = client.post(
        f"/api/v1/projects/{pid}/modules", headers=auth_headers, json={"name": "Auth"}
    ).json()["data"]
    assert (
        client.post(
            f"/api/v1/projects/{pid}/modules", headers=auth_headers, json={"name": "Auth"}
        ).status_code
        == 409
    )
    m2 = client.post(
        f"/api/v1/projects/{pid}/modules",
        headers=auth_headers,
        json={"name": "OAuth", "parent_id": m1["id"]},
    ).json()["data"]
    assert client.get(f"/api/v1/projects/{pid}/modules", headers=auth_headers).status_code == 200
    # Self-parent blocked
    assert (
        client.patch(
            f"/api/v1/projects/{pid}/modules/{m1['id']}",
            headers=auth_headers,
            json={"expected_version": 1, "parent_id": m1["id"]},
        ).status_code
        == 422
    )
    # Cycle blocked
    assert (
        client.patch(
            f"/api/v1/projects/{pid}/modules/{m1['id']}",
            headers=auth_headers,
            json={"expected_version": 1, "parent_id": m2["id"]},
        ).status_code
        == 422
    )
    # Valid module update
    assert (
        client.patch(
            f"/api/v1/projects/{pid}/modules/{m2['id']}",
            headers=auth_headers,
            json={"expected_version": 1, "description": "SSO/OAuth"},
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"/api/v1/projects/{pid}/modules/{m2['id']}",
            headers=auth_headers,
            json={"expected_version": 1, "description": "stale"},
        ).status_code
        == 409
    )

    # Environments (production blocked) & Builds
    assert (
        client.post(
            f"/api/v1/projects/{pid}/environments",
            headers=auth_headers,
            json={"name": "Prod", "kind": "production", "base_url": "https://prod.example.com"},
        ).status_code
        == 400
    )
    env = client.post(
        f"/api/v1/projects/{pid}/environments",
        headers=auth_headers,
        json={"name": "QA", "kind": "qa", "base_url": "https://qa.example.test"},
    ).json()["data"]
    assert (
        client.post(
            f"/api/v1/projects/{pid}/environments",
            headers=auth_headers,
            json={"name": "QA", "kind": "qa"},
        ).status_code
        == 409
    )
    assert (
        len(client.get(f"/api/v1/projects/{pid}/environments", headers=auth_headers).json()["data"])
        == 1
    )

    bld = client.post(
        f"/api/v1/projects/{pid}/builds",
        headers=auth_headers,
        json={"environment_id": env["id"], "label": "v1.0.0"},
    )
    assert bld.status_code == 201
    assert (
        client.post(
            f"/api/v1/projects/{pid}/builds",
            headers=auth_headers,
            json={"environment_id": env["id"], "label": "v1.0.0"},
        ).status_code
        == 409
    )
    assert (
        len(client.get(f"/api/v1/projects/{pid}/builds", headers=auth_headers).json()["data"]) == 1
    )

    # Archive project
    arch = client.patch(
        f"/api/v1/projects/{pid}",
        headers=auth_headers,
        json={"expected_version": upd.json()["data"]["version"], "archived": True},
    )
    assert arch.status_code == 200
    assert arch.json()["data"]["archived_at"] is not None


@pytest.mark.integration
def test_sources_reqs_cases_bugs_chats_and_exports_routes(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    p = client.post(
        "/api/v1/projects", headers=auth_headers, json={"name": "Edge QA", "key": "EDGE"}
    ).json()["data"]
    pid = p["id"]

    # Paste source + list + get
    src = client.post(
        f"/api/v1/projects/{pid}/sources/paste",
        headers=auth_headers,
        json={"filename": "spec", "text": "Users can reset password via email link."},
    ).json()["data"]
    assert src["filename"].endswith(".md")
    assert (
        len(client.get(f"/api/v1/projects/{pid}/sources", headers=auth_headers).json()["data"]) == 1
    )
    assert (
        client.get(f"/api/v1/projects/{pid}/sources/{src['id']}", headers=auth_headers).status_code
        == 200
    )

    # Requirement create + revise + conflict + filter
    req = client.post(
        f"/api/v1/projects/{pid}/requirements",
        headers=auth_headers,
        json={
            "title": "Forgot Password",
            "content": "Reset link expires in 30 minutes.",
            "source_document_id": src["id"],
        },
    ).json()["data"]
    req_v2 = client.patch(
        f"/api/v1/projects/{pid}/requirements/{req['id']}",
        headers=auth_headers,
        json={
            "expected_version": 1,
            "content": "Reset link expires in 15 minutes.",
            "approve": True,
        },
    ).json()["data"]
    assert req_v2["revision_no"] == 2
    assert (
        client.patch(
            f"/api/v1/projects/{pid}/requirements/{req['id']}",
            headers=auth_headers,
            json={"expected_version": 1, "content": "stale"},
        ).status_code
        == 409
    )
    filtered_reqs = client.get(
        f"/api/v1/projects/{pid}/requirements", headers=auth_headers, params={"search": "Forgot"}
    ).json()["data"]
    assert len(filtered_reqs) == 1

    # Case create, revise, revision history, duplicate block, discard approved block, bulk action
    tc = client.post(
        f"/api/v1/projects/{pid}/cases",
        headers=auth_headers,
        json={
            "title": "Valid password reset email",
            "case_type": "positive",
            "priority": "P1",
            "steps": [{"action": "Request reset", "expected": "Reset email sent"}],
            "requirement_revision_ids": [req_v2["current_revision_id"]],
            "as_draft": False,
        },
    ).json()["data"]
    # Duplicate manual approved case blocked without confirm
    assert (
        client.post(
            f"/api/v1/projects/{pid}/cases",
            headers=auth_headers,
            json={
                "title": "Valid password reset email",
                "steps": [{"action": "a", "expected": "e"}],
                "as_draft": False,
            },
        ).status_code
        == 409
    )
    # Cannot discard approved current revision
    assert (
        client.post(
            f"/api/v1/projects/{pid}/cases/{tc['id']}/discard",
            headers=auth_headers,
            json={"expected_version": tc["version"]},
        ).status_code
        == 422
    )
    # Revise creates draft rev 2 while preserving approved rev 1
    tc_r2 = client.patch(
        f"/api/v1/projects/{pid}/cases/{tc['id']}",
        headers=auth_headers,
        json={"expected_version": tc["version"], "title": "Valid password reset email v2"},
    ).json()["data"]
    assert tc_r2["revision_no"] == 2
    assert (
        len(
            client.get(
                f"/api/v1/projects/{pid}/cases/{tc['id']}/revisions", headers=auth_headers
            ).json()["data"]
        )
        == 2
    )
    # Discarding draft rev 2 reverts pointer back to approved rev 1
    disc = client.post(
        f"/api/v1/projects/{pid}/cases/{tc['id']}/discard",
        headers=auth_headers,
        json={"expected_version": tc_r2["version"]},
    ).json()["data"]
    assert disc["lifecycle"] == "approved"

    # Bulk action with 1 valid draft + 1 bad ID
    d1 = client.post(
        f"/api/v1/projects/{pid}/cases",
        headers=auth_headers,
        json={
            "title": "Expired reset link",
            "steps": [{"action": "Open link", "expected": "Error shown"}],
        },
    ).json()["data"]
    bulk = client.post(
        f"/api/v1/projects/{pid}/cases/bulk-action",
        headers=auth_headers,
        json={
            "action": "approve",
            "items": [
                {"case_id": d1["id"], "expected_version": d1["version"]},
                {"case_id": "nonexistent", "expected_version": 1},
            ],
            "confirm_duplicate": True,
        },
    ).json()["data"]
    assert len(bulk["succeeded"]) == 1
    assert len(bulk["failed"]) == 1

    # Bugs create, update, similar detection, transitions, list, exports
    b1 = client.post(
        f"/api/v1/projects/{pid}/bugs",
        headers=auth_headers,
        json={
            "title": "Reset link fails after 15 minutes",
            "steps": ["Request link", "Wait 15m"],
            "expected": "Clear expiry message",
            "actual": "500 error",
            "environment_label": "QA",
            "build_label": "v1.0.0",
            "severity": "High",
            "priority": "P1",
            "reproducibility": "Always",
            "related_case_id": tc["id"],
        },
    ).json()["data"]
    assert b1["missing_fields"] == []
    b2 = client.post(
        f"/api/v1/projects/{pid}/bugs",
        headers=auth_headers,
        json={"title": "Reset link fails after 15 minutes!"},
    )
    assert len(b2.json()["meta"]["similar_bugs"]) >= 1
    b1_upd = client.patch(
        f"/api/v1/projects/{pid}/bugs/{b1['id']}",
        headers=auth_headers,
        json={"expected_version": 1, "retest_note": "Confirmed on QA"},
    ).json()["data"]
    assert (
        client.post(
            f"/api/v1/projects/{pid}/bugs/{b1['id']}/transition",
            headers=auth_headers,
            json={"expected_version": b1_upd["version"], "to_status": "Closed"},
        ).status_code
        == 422
    )  # invalid jump Draft -> Closed
    assert (
        client.post(
            f"/api/v1/projects/{pid}/bugs/{b1['id']}/transition",
            headers=auth_headers,
            json={"expected_version": b1_upd["version"], "to_status": "Rejected", "note": ""},
        ).status_code
        == 422
    )  # rationale required
    opened = client.post(
        f"/api/v1/projects/{pid}/bugs/{b1['id']}/transition",
        headers=auth_headers,
        json={"expected_version": b1_upd["version"], "to_status": "Open", "note": "Verified"},
    ).json()["data"]
    assert opened["status"] == "Open"
    assert (
        len(
            client.get(
                f"/api/v1/projects/{pid}/bugs",
                headers=auth_headers,
                params={"status": "Open", "search": "Reset"},
            ).json()["data"]
        )
        == 1
    )

    # Export bugs CSV + XLSX + list exports
    e_csv = client.post(
        f"/api/v1/projects/{pid}/exports",
        headers=auth_headers,
        json={"export_type": "bugs", "format": "csv", "scope": "all"},
    ).json()["data"]
    e_xlsx = client.post(
        f"/api/v1/projects/{pid}/exports",
        headers=auth_headers,
        json={"export_type": "bugs", "format": "xlsx", "scope": "reviewed"},
    ).json()["data"]
    assert client.get(
        f"/api/v1/projects/{pid}/exports/{e_csv['id']}/content", headers=auth_headers
    ).content.startswith(b"\xef\xbb\xbf")
    assert (
        len(
            client.get(
                f"/api/v1/projects/{pid}/exports/{e_xlsx['id']}/content", headers=auth_headers
            ).content
        )
        > 100
    )
    assert (
        len(client.get(f"/api/v1/projects/{pid}/exports", headers=auth_headers).json()["data"]) == 2
    )

    # Chats list + AI analyze empty error + cancel job route
    chat = client.post(
        f"/api/v1/projects/{pid}/chats", headers=auth_headers, json={"title": "C1"}
    ).json()["data"]
    assert (
        len(client.get(f"/api/v1/projects/{pid}/chats", headers=auth_headers).json()["data"]) == 1
    )
    assert (
        client.post(f"/api/v1/projects/{pid}/ai/analyze", headers=auth_headers, json={}).status_code
        == 422
    )
    assert client.get("/api/v1/jobs/nonexistent", headers=auth_headers).status_code == 404
    assert chat["id"]
