"""Task 3: End-to-end functional acceptance tests across 5 synthetic QA flows.

Flows: Login, Registration, Forgot Password, Product Search, Checkout.
Uses deterministic MockProvider to verify TestPilot AI application logic, traceability,
duplicate detection, bug reports, severity/priority suggestions, and CSV/XLSX exports.
Note: Live Ollama quality is verified separately in `test_live_ollama.py` (never conflated!).
"""

from __future__ import annotations

import csv
import io

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

SYNTHETIC_FLOWS = [
    {
        "title": "User Login",
        "content": (
            "Users sign in with valid registered email and password (8-64 chars). "
            "Invalid credentials display a generic error. Account lockout duration is unspecified."
        ),
        "dup_title": "User Login positive verification scenario",
        "bug_notes": "Login submit button shows blank screen when password has 65 characters.",
        "bug_expected": "Inline validation error shown for password > 64 chars.",
        "bug_actual": "Blank screen after clicking Log in.",
        "severity": "High",
        "priority": "P1",
    },
    {
        "title": "User Registration",
        "content": (
            "New users register with unique email, password (8-64 chars, >=1 letter, >=1 digit), "
            "and matching confirm password. Duplicate emails are rejected."
        ),
        "dup_title": "User Registration positive verification scenario",
        "bug_notes": "Duplicate email registration returned HTTP 500.",
        "bug_expected": "409 Conflict with friendly message 'Email already registered'.",
        "bug_actual": "HTTP 500 Internal Server Error.",
        "severity": "High",
        "priority": "P1",
    },
    {
        "title": "Forgot Password",
        "content": (
            "Users request a password reset link by email. Response does not reveal whether "
            "the email exists. Reset token expires after 15 minutes and is single-use."
        ),
        "dup_title": "Forgot Password positive verification scenario",
        "bug_notes": "Reset token could be reused twice before expiry.",
        "bug_expected": "Second use of token is rejected as expired/invalid.",
        "bug_actual": "Second password change succeeded.",
        "severity": "Critical",
        "priority": "P0",
    },
    {
        "title": "Product Search",
        "content": (
            "Users search catalog by keyword (1-100 chars). Empty query shows validation hint. "
            "Zero-match query displays 'No products found'. Pagination returns 20 items per page."
        ),
        "dup_title": "Product Search positive verification scenario",
        "bug_notes": "Query with 101 characters truncated silently without warning.",
        "bug_expected": "Validation message warns max 100 chars.",
        "bug_actual": "Truncated to 100 chars silently.",
        "severity": "Low",
        "priority": "P3",
    },
    {
        "title": "Checkout",
        "content": (
            "Authenticated user checks out with >=1 cart item, valid shipping address, and promo code. "
            "Discount capped at 20%. Quantity must be between 1 and 99 per SKU."
        ),
        "dup_title": "Checkout positive verification scenario",
        "bug_notes": "Promo code applied 25% discount exceeding 20% cap.",
        "bug_expected": "Discount capped at 20%.",
        "bug_actual": "25% discount applied on order summary.",
        "severity": "High",
        "priority": "P1",
    },
]


@pytest.mark.integration
def test_five_flow_functional_acceptance(client: TestClient, auth_headers: dict[str, str]) -> None:
    proj = client.post(
        "/api/v1/projects",
        headers=auth_headers,
        json={
            "name": "Sample Shop 5-Flow Acceptance",
            "key": "SHOP5",
            "scope_acknowledged": True,
        },
    ).json()["data"]
    pid = proj["id"]

    created_req_ids: list[str] = []
    created_case_ids: list[str] = []
    created_bug_ids: list[str] = []

    for flow in SYNTHETIC_FLOWS:
        # 1) Create requirement with traceability source
        src = client.post(
            f"/api/v1/projects/{pid}/sources/paste",
            headers=auth_headers,
            json={
                "filename": f"{flow['title'].lower().replace(' ', '_')}.md",
                "text": flow["content"],
            },
        ).json()["data"]
        req = client.post(
            f"/api/v1/projects/{pid}/requirements",
            headers=auth_headers,
            json={
                "title": flow["title"],
                "content": flow["content"],
                "source_document_id": src["id"],
            },
        ).json()["data"]
        created_req_ids.append(req["display_id"])

        # 2) Generate positive, negative, and boundary test cases linked to requirement
        gen_resp = client.post(
            f"/api/v1/projects/{pid}/ai/test-cases",
            headers=auth_headers,
            json={
                "requirement_revision_ids": [req["current_revision_id"]],
                "types": ["positive", "negative", "boundary"],
                "max_cases": 3,
                "instructions": f"Cover {flow['title']} thoroughly.",
            },
        )
        assert gen_resp.status_code == 202
        gen_job = client.get(
            f"/api/v1/jobs/{gen_resp.json()['data']['job_id']}", headers=auth_headers
        ).json()["data"]
        assert gen_job["state"] == "succeeded"
        draft_ids = gen_job["output"]["draft_case_ids"]
        assert len(draft_ids) == 3

        seen_types: set[str] = set()
        for cid in draft_ids:
            c = client.get(f"/api/v1/projects/{pid}/cases/{cid}", headers=auth_headers).json()[
                "data"
            ]
            seen_types.add(c["case_type"])
            # Traceability check
            assert req["display_id"] in c["requirement_ids"]
            # Approve case
            app_resp = client.post(
                f"/api/v1/projects/{pid}/cases/{cid}/approve",
                headers=auth_headers,
                json={"expected_version": c["version"], "confirm_duplicate": True},
            )
            assert app_resp.status_code == 200
            created_case_ids.append(cid)
        assert {"positive", "negative", "boundary"}.issubset(seen_types)

        # 3) Duplicate detection check on manual case with near-identical title
        dup_resp = client.post(
            f"/api/v1/projects/{pid}/cases",
            headers=auth_headers,
            json={
                "title": "Positive verification scenario #1",
                "case_type": "positive",
                "steps": [{"action": "Check", "expected": "Works"}],
                "as_draft": True,
            },
        )
        assert dup_resp.status_code == 201
        if len(created_req_ids) > 1:
            assert len(dup_resp.json()["meta"]["duplicate_warnings"]) >= 1
        # Discard duplicate draft so approved count stays clean
        dup_case = dup_resp.json()["data"]
        client.post(
            f"/api/v1/projects/{pid}/cases/{dup_case['id']}/discard",
            headers=auth_headers,
            json={"expected_version": dup_case["version"]},
        )

        # 4) AI bug draft + manual severity/priority rationale review
        bug_job_resp = client.post(
            f"/api/v1/projects/{pid}/ai/bug-draft",
            headers=auth_headers,
            json={
                "notes": flow["bug_notes"],
                "expected": flow["bug_expected"],
                "actual": flow["bug_actual"],
                "environment_label": "QA",
                "build_label": "v1.0.0-rc1",
                "case_id": draft_ids[0],
            },
        )
        assert bug_job_resp.status_code == 202
        bug_job = client.get(
            f"/api/v1/jobs/{bug_job_resp.json()['data']['job_id']}", headers=auth_headers
        ).json()["data"]
        assert bug_job["state"] == "succeeded"
        bug = client.get(
            f"/api/v1/projects/{pid}/bugs/{bug_job['output']['bug_id']}", headers=auth_headers
        ).json()["data"]
        assert bug["actual"] == flow["bug_actual"]
        assert bug["severity_rationale"]
        assert bug["priority_rationale"]
        # Tester reviews and confirms flow-specific severity/priority
        reviewed = client.patch(
            f"/api/v1/projects/{pid}/bugs/{bug['id']}",
            headers=auth_headers,
            json={
                "expected_version": bug["version"],
                "severity": flow["severity"],
                "priority": flow["priority"],
            },
        ).json()["data"]
        assert reviewed["severity"] == flow["severity"]
        assert reviewed["priority"] == flow["priority"]
        created_bug_ids.append(bug["id"])

    assert len(created_req_ids) == 5
    assert len(created_case_ids) == 15
    assert len(created_bug_ids) == 5

    # 5) Excel & CSV exports for all approved cases and bugs
    case_xlsx = client.post(
        f"/api/v1/projects/{pid}/exports",
        headers=auth_headers,
        json={"export_type": "cases", "format": "xlsx", "scope": "approved"},
    ).json()["data"]
    assert case_xlsx["row_count"] == 15
    wb = load_workbook(
        io.BytesIO(
            client.get(
                f"/api/v1/projects/{pid}/exports/{case_xlsx['id']}/content", headers=auth_headers
            ).content
        )
    )
    assert wb.sheetnames == ["Cases", "Steps"]
    assert wb["Cases"].max_row == 16  # header + 15 approved cases
    assert wb["Steps"].max_row == 31  # header + 15 cases * 2 steps

    bug_xlsx = client.post(
        f"/api/v1/projects/{pid}/exports",
        headers=auth_headers,
        json={"export_type": "bugs", "format": "xlsx", "scope": "all"},
    ).json()["data"]
    assert bug_xlsx["row_count"] == 5

    case_csv = client.post(
        f"/api/v1/projects/{pid}/exports",
        headers=auth_headers,
        json={"export_type": "cases", "format": "csv", "scope": "approved"},
    ).json()["data"]
    csv_raw = client.get(
        f"/api/v1/projects/{pid}/exports/{case_csv['id']}/content", headers=auth_headers
    ).content
    assert csv_raw.startswith(b"\xef\xbb\xbf")
    parsed_rows = list(csv.reader(io.StringIO(csv_raw.decode("utf-8-sig"))))
    assert len(parsed_rows) == 31
