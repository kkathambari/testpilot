"""Phase 3 AI reliability, consistency, specificity & classification regression tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from app.ai.consistency import (
    check_assertion_specificity,
    check_case_consistency,
    check_execution_feasibility,
    check_test_type_alignment,
    check_unsupported_assumptions,
)
from app.ai.prompts import GENERATE_CASES_SYSTEM_PROMPT, PROMPT_VERSION
from app.ai.test_design import generate_deterministic_cases

ROOT = Path(__file__).resolve().parent.parent.parent


@pytest.mark.unit
def test_prompt_v32_remains_domain_neutral_with_anti_vagueness_rules() -> None:
    low = GENERATE_CASES_SYSTEM_PROMPT.lower()
    assert PROMPT_VERSION == "v3.2"
    assert "avoid vague phrases" in low
    assert "unauthorized" in low
    for forbidden in ("req-001", "promo", "64-char", "lockout"):
        assert forbidden not in low


@pytest.mark.unit
def test_req001_and_req003_privacy_contradictions_caught_as_blocked() -> None:
    req001 = (
        "Users sign in with registered email and password (8-64 chars). "
        "Invalid credentials display a generic error without revealing whether the email exists."
    )
    case_req001 = {
        "title": "Login with Nonexistent Email",
        "type": "negative",
        "preconditions": ["User is on login page"],
        "steps": [
            {
                "action": "Enter nonexistent email and password",
                "expected": "The system correctly identifies an non-existent email address and redirects the user.",
            }
        ],
        "expected_summary": "The system correctly identifies an non-existent email address and redirects the user.",
    }
    rep1 = check_case_consistency(case_req001, requirement_id="REQ-001", requirement_text=req001)
    assert rep1.status == "BLOCKED"
    assert "privacy_email_disclosure" in {i.code for i in rep1.issues}

    req003 = (
        "Users request a password reset link by email. "
        "Response does not leak whether the email exists."
    )
    case_req003 = {
        "title": "Boundary Value Scenario - Email Existence",
        "type": "boundary",
        "preconditions": ["User is on reset page"],
        "steps": [
            {
                "action": "Submit reset request",
                "expected": "System correctly handles boundary value scenarios where an email either exists or does not exist.",
            }
        ],
        "expected_summary": "System correctly handles boundary value scenarios where an email either exists or does not exist.",
    }
    rep3 = check_case_consistency(case_req003, requirement_id="REQ-003", requirement_text=req003)
    assert rep3.status == "BLOCKED"
    assert "privacy_email_disclosure" in {i.code for i in rep3.issues}

    # Properly worded non-disclosure expectation must NOT trigger a false positive!
    good_case = {
        "title": "Reset request for unknown email",
        "type": "negative",
        "preconditions": ["User is on reset page"],
        "steps": [
            {
                "action": "Submit unknown email address",
                "expected": "Displays generic confirmation without revealing whether the email exists.",
            }
        ],
        "expected_summary": "Generic confirmation shown without revealing whether the email exists.",
    }
    rep_ok = check_case_consistency(good_case, requirement_id="REQ-003", requirement_text=req003)
    assert rep_ok.status == "OK"


@pytest.mark.unit
def test_authorization_violation_caught_as_blocked() -> None:
    req = "Only authorized Admin users can delete projects. Unauthorized users must be denied."
    bad_case = {
        "title": "Unauthorized deletion attempt",
        "type": "negative",
        "preconditions": ["Signed in as Viewer"],
        "steps": [
            {
                "action": "Send delete request without permission",
                "expected": "Request succeeds and returns 200.",
            }
        ],
        "expected_summary": "Action succeeds and project is removed.",
    }
    rep = check_case_consistency(bad_case, requirement_id="DEV-AZ-01", requirement_text=req)
    assert rep.status == "BLOCKED"
    assert "authorization_violation" in {i.code for i in rep.issues}


@pytest.mark.unit
def test_assertion_specificity_and_test_type_alignment_and_assumptions() -> None:
    vague = {
        "title": "Invalid email registration",
        "type": "positive",
        "preconditions": ["On registration form"],
        "steps": [
            {"action": "Submit user@", "expected": "System works correctly and returns HTTP 422."}
        ],
        "expected_summary": "Validation happens with appropriate message.",
    }
    assert check_assertion_specificity(vague, requirement_id="DEV-VL-02")
    assert any(
        i.code == "misclassified_test_type"
        for i in check_test_type_alignment(vague, requirement_id="DEV-VL-02")
    )
    assert any(
        i.code == "unsupported_http_code"
        for i in check_unsupported_assumptions(
            vague,
            requirement_id="DEV-VL-02",
            requirement_text="Malformed emails show an inline format error.",
        )
    )
    assert check_execution_feasibility(
        {"steps": [], "preconditions": []}, requirement_id="DEV-VL-02"
    )

    boundary_mislabeled = {
        "title": "Password length below minimum boundary",
        "type": "validation",
        "preconditions": ["On login form"],
        "steps": [{"action": "Enter 7 chars", "expected": "Displays length validation error."}],
        "expected_summary": "Form rejects 7-char password with inline error.",
    }
    assert any(
        i.code == "misclassified_boundary_type"
        for i in check_test_type_alignment(boundary_mislabeled, requirement_id="DEV-BV-01")
    )


@pytest.mark.unit
def test_deterministic_engine_passes_dev30_and_holdout10_with_zero_blocked() -> None:
    for fname in ("ai_reliability_dev_30.json", "ai_reliability_holdout_10.json"):
        data = json.loads((ROOT / "eval" / fname).read_text(encoding="utf-8"))
        assert len(data["requirements"]) >= 10
        seen_ids: set[str] = set()
        for req in data["requirements"]:
            assert req["req_id"] not in seen_ids
            seen_ids.add(req["req_id"])
            cases = generate_deterministic_cases(
                req_id=req["req_id"],
                title=req["title"],
                text=req["text"],
                max_cases=6,
            )
            assert len(cases) >= 1
            for c in cases:
                d = c.to_dict()
                assert req["req_id"] in d["requirement_refs"]
                rep = check_case_consistency(
                    d, requirement_id=req["req_id"], requirement_text=req["text"]
                )
                assert rep.status != "BLOCKED", f"{req['req_id']} {d['title']}: {rep.issues}"
