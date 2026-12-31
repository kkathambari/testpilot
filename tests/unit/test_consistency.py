"""Unit tests for Phase 1B Task 3 requirement-consistency & contradiction detection."""

from __future__ import annotations

import pytest
from app.ai.consistency import check_case_consistency

LOGIN_REQ = (
    "Users sign in with registered email and password (8-64 chars, >=1 letter, >=1 digit). "
    "Invalid credentials display a generic error without revealing whether the email exists. "
    "Account lockout duration after repeated failed attempts is NOT specified."
)
RESET_REQ = (
    "Users request a password reset link by email. Response does not leak whether the email exists. "
    "Reset token expires after 15 minutes and is single-use. Rate limit is NOT specified."
)
CHECKOUT_REQ = (
    "Authenticated users check out with >=1 cart item, valid shipping address, and optional promo code. "
    "Promo discount is capped at 20%. SKU quantity must be between 1 and 99."
)


@pytest.mark.unit
def test_flags_hallucinated_lockout() -> None:
    case = {
        "title": "Negative login",
        "steps": [{"action": "Enter invalid password", "expected": "Generic error"}],
        "expected_summary": "Generic error displayed and account lockout after repeated failed attempts.",
    }
    report = check_case_consistency(case, requirement_id="REQ-001", requirement_text=LOGIN_REQ)
    assert report.status == "NEEDS_REQUIREMENT_CLARIFICATION"
    assert any(i.code == "hallucinated_lockout" for i in report.issues)


@pytest.mark.unit
def test_blocks_privacy_email_disclosure_contradiction() -> None:
    case = {
        "title": "Negative - Non-Existent Email",
        "steps": [{"action": "Submit unknown email", "expected": "Error: email does not exist."}],
        "expected_summary": "The user is informed that their email address does not exist.",
    }
    report = check_case_consistency(case, requirement_id="REQ-003", requirement_text=RESET_REQ)
    assert report.status == "BLOCKED"
    assert any(i.code == "privacy_email_disclosure" for i in report.issues)


@pytest.mark.unit
def test_blocks_password_boundary_and_token_contradictions() -> None:
    pw_case = {
        "title": "Login with 7-char password",
        "steps": [{"action": "Submit 7-char password", "expected": "Successfully log in."}],
        "expected_summary": "Login succeeds with 7-char password.",
    }
    pw_report = check_case_consistency(
        pw_case, requirement_id="REQ-001", requirement_text=LOGIN_REQ
    )
    assert pw_report.status == "BLOCKED"
    assert any(i.code == "password_boundary_contradiction" for i in pw_report.issues)

    tok_case = {
        "title": "Reuse reset token",
        "steps": [{"action": "Reuse token a second time", "expected": "Password changed twice."}],
        "expected_summary": "Second reset succeeds.",
    }
    tok_report = check_case_consistency(
        tok_case, requirement_id="REQ-003", requirement_text=RESET_REQ
    )
    assert tok_report.status == "BLOCKED"
    assert any(i.code == "single_use_token_contradiction" for i in tok_report.issues)

    exp_case = {
        "title": "Expired reset token",
        "steps": [{"action": "Wait 16 minutes and submit token", "expected": "Reset succeeds."}],
        "expected_summary": "Password is changed after 16 minutes.",
    }
    exp_report = check_case_consistency(
        exp_case, requirement_id="REQ-003", requirement_text=RESET_REQ
    )
    assert exp_report.status == "BLOCKED"
    assert any(i.code == "token_expiry_contradiction" for i in exp_report.issues)


@pytest.mark.unit
def test_flags_promo_contradiction_step_order_and_clean_case() -> None:
    promo_bad = {
        "title": "Promo discount > 20%",
        "steps": [
            {"action": "Click checkout button", "expected": "Checkout clicked"},
            {
                "action": "Enter invalid promo code with 25% discount",
                "expected": "Discount applied as expected",
            },
        ],
        "expected_summary": "Redirected back with error message because discount exceeds 20%.",
    }
    rep = check_case_consistency(promo_bad, requirement_id="REQ-005", requirement_text=CHECKOUT_REQ)
    assert rep.status == "BLOCKED"
    codes = {i.code for i in rep.issues}
    assert "promo_self_contradiction" in codes
    assert "promo_step_order" in codes

    clean_case = {
        "title": "Login rejects 7-char password",
        "steps": [
            {"action": "Enter <valid_email> and <7_char_pw>", "expected": "Generic error shown."}
        ],
        "expected_summary": "7-character password fails login with a generic error.",
    }
    clean_rep = check_case_consistency(
        clean_case, requirement_id="REQ-001", requirement_text=LOGIN_REQ
    )
    assert clean_rep.status == "OK"
    assert clean_rep.issues == []


@pytest.mark.unit
def test_strict_generated_case_draft_requires_traceability_or_exploratory() -> None:
    from app.ai.schemas import GeneratedCaseDraft
    from pydantic import ValidationError as PydanticValidationError

    base = {
        "title": "Test missing req ref",
        "requirement_refs": [],
        "requirement_revision": 1,
        "test_objective": "Check missing requirement ref rejection.",
        "test_technique": "negative_testing",
        "type": "negative",
        "priority": "P1",
        "preconditions": ["On login page"],
        "input_data": ["<invalid_pw>"],
        "steps": [{"action": "Submit invalid password", "expected": "Generic error"}],
        "expected_summary": "Generic error displayed.",
        "confirmed_facts": ["Password 8-64 chars"],
        "assumptions": [],
        "unanswered_questions": [],
    }
    # Non-exploratory with empty requirement_refs -> rejected!
    with pytest.raises(PydanticValidationError):
        GeneratedCaseDraft.model_validate({**base, "is_exploratory": False})

    # Explicitly exploratory with empty requirement_refs -> accepted and flagged!
    exp = GeneratedCaseDraft.model_validate({**base, "is_exploratory": True})
    assert exp.is_exploratory is True
    assert exp.requirement_refs == []

    # Omitting mandatory fields (e.g. type/priority/assumptions) -> rejected (no silent defaults!)
    missing_type = {k: v for k, v in base.items() if k != "type"}
    with pytest.raises(PydanticValidationError):
        GeneratedCaseDraft.model_validate({**missing_type, "requirement_refs": ["REQ-001"]})
