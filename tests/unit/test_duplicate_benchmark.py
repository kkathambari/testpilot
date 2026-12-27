"""Labeled benchmark measuring polarity-aware duplicate detector precision & recall (Phase 1B Task 5)."""

from __future__ import annotations

import pytest
from app.services.cases import compute_case_similarity

# (label_is_duplicate, case_a_kwargs, case_b_kwargs)
LABELED_PAIRS: list[tuple[bool, dict, dict]] = [
    # ---- Genuine duplicates (True Positives expected) ----
    (
        True,
        {
            "title": "Registration rejects password below 8 characters",
            "case_type": "boundary",
            "preconditions": ["On registration page"],
            "inputs": "Enter password length 7 chars",
            "expected": "Error message password too short",
        },
        {
            "title": "Registration fails for password shorter than 8 characters",
            "case_type": "boundary",
            "preconditions": ["On registration page"],
            "inputs": "Enter password length 7 chars",
            "expected": "Error message password too short",
        },
    ),
    (
        True,
        {
            "title": "Checkout rejects invalid promo code",
            "case_type": "negative",
            "preconditions": ["Authenticated user with 1 cart item"],
            "inputs": "Enter invalid promo code abc123",
            "expected": "Validation error invalid promo code",
        },
        {
            "title": "Validation error for incorrect promo code at checkout",
            "case_type": "negative",
            "preconditions": ["Authenticated user with 1 cart item"],
            "inputs": "Enter invalid promo code abc123",
            "expected": "Validation error invalid promo code",
        },
    ),
    (
        True,
        {
            "title": "Forgot password link expires after 15 minutes",
            "case_type": "boundary",
            "preconditions": ["Reset link requested"],
            "inputs": "Wait 16 minutes and open reset link",
            "expected": "Error reset link has expired",
        },
        {
            "title": "Reset token expiration after 15 minutes",
            "case_type": "boundary",
            "preconditions": ["Reset link requested"],
            "inputs": "Wait 16 minutes and open reset link",
            "expected": "Error reset link has expired",
        },
    ),
    (
        True,
        {
            "title": "Login succeeds with valid email and password",
            "case_type": "positive",
            "preconditions": ["Registered user exists"],
            "inputs": "Enter valid email and valid password",
            "expected": "User is logged in",
        },
        {
            "title": "Valid user login succeeds",
            "case_type": "positive",
            "preconditions": ["Registered user exists"],
            "inputs": "Enter valid email and valid password",
            "expected": "User is logged in",
        },
    ),
    (
        True,
        {
            "title": "Empty search query displays validation hint",
            "case_type": "negative",
            "preconditions": ["On catalog page"],
            "inputs": "Submit empty search query",
            "expected": "Validation hint shown",
        },
        {
            "title": "Negative search with empty query shows hint",
            "case_type": "negative",
            "preconditions": ["On catalog page"],
            "inputs": "Submit empty search query",
            "expected": "Validation hint shown",
        },
    ),
    # ---- Distinct but similar (True Negatives expected) ----
    (
        False,
        {
            "title": "Registration with Valid Email",
            "case_type": "positive",
            "preconditions": ["On registration page"],
            "inputs": "Enter valid unique email",
            "expected": "Registration succeeds",
        },
        {
            "title": "Registration with Invalid Email",
            "case_type": "negative",
            "preconditions": ["On registration page"],
            "inputs": "Enter invalid email format",
            "expected": "Error invalid email",
        },
    ),
    (
        False,
        {
            "title": "Short Password (7 chars)",
            "case_type": "boundary",
            "preconditions": ["On login page"],
            "inputs": "Enter password with 7 chars",
            "expected": "Generic error message",
        },
        {
            "title": "Long Password (65 chars)",
            "case_type": "boundary",
            "preconditions": ["On login page"],
            "inputs": "Enter password with 65 chars",
            "expected": "Generic error message",
        },
    ),
    (
        False,
        {
            "title": "Positive - Valid Email",
            "case_type": "positive",
            "preconditions": ["On forgot password page"],
            "inputs": "Enter valid registered email",
            "expected": "Reset link sent",
        },
        {
            "title": "Negative - Invalid Email",
            "case_type": "negative",
            "preconditions": ["On forgot password page"],
            "inputs": "Enter invalid email",
            "expected": "Generic response",
        },
    ),
    (
        False,
        {
            "title": "Negative Search - Empty Query",
            "case_type": "negative",
            "preconditions": ["On catalog page"],
            "inputs": "Submit empty query",
            "expected": "Validation hint displayed",
        },
        {
            "title": "Negative Search - Zero-Match Query",
            "case_type": "negative",
            "preconditions": ["On catalog page"],
            "inputs": "Submit nonexistent sku keyword zzz999",
            "expected": "No products found",
        },
    ),
    (
        False,
        {
            "title": "Minimum password length (8 chars)",
            "case_type": "boundary",
            "preconditions": ["On login page"],
            "inputs": "Enter password length 8",
            "expected": "Login succeeds",
        },
        {
            "title": "Maximum password length (64 chars)",
            "case_type": "boundary",
            "preconditions": ["On login page"],
            "inputs": "Enter password length 64",
            "expected": "Login succeeds",
        },
    ),
    (
        False,
        {
            "title": "Positive Case - User Checks Out with Valid Promo Code",
            "case_type": "positive",
            "preconditions": ["Cart has 1 item"],
            "inputs": "Enter valid promo code SAVE10",
            "expected": "Checkout succeeds with 10% discount",
        },
        {
            "title": "Negative Case - User Checks Out with Invalid Promo Code",
            "case_type": "negative",
            "preconditions": ["Cart has 1 item"],
            "inputs": "Enter invalid promo code BAD",
            "expected": "Error message shown",
        },
    ),
]


@pytest.mark.unit
def test_duplicate_detector_precision_and_recall() -> None:
    threshold = 0.68
    tp = fp = tn = fn = 0
    for is_dup, a, b in LABELED_PAIRS:
        score = compute_case_similarity(
            title_a=a["title"],
            title_b=b["title"],
            case_type_a=a["case_type"],
            case_type_b=b["case_type"],
            preconditions_a=a["preconditions"],
            preconditions_b=b["preconditions"],
            inputs_a=a["inputs"],
            inputs_b=b["inputs"],
            expected_a=a["expected"],
            expected_b=b["expected"],
        )
        pred_dup = score >= threshold
        if pred_dup and is_dup:
            tp += 1
        elif pred_dup and not is_dup:
            fp += 1
        elif not pred_dup and not is_dup:
            tn += 1
        else:
            fn += 1

    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    assert precision == 1.0, f"Unexpected false positives: tp={tp}, fp={fp}, tn={tn}, fn={fn}"
    assert recall >= 0.8, f"Low recall: tp={tp}, fp={fp}, tn={tn}, fn={fn}"
