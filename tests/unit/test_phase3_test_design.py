"""Unit tests for Phase 3 classical deterministic test-design engine."""

from __future__ import annotations

import pytest
from app.ai.test_design import (
    generate_boundary_cases,
    generate_decision_table,
    generate_deterministic_cases,
    generate_pairwise_matrix,
    generate_state_transitions,
    parse_requirement_spec,
)


@pytest.mark.unit
def test_parse_and_generate_bva_strictly_from_explicit_constraints() -> None:
    parsed = parse_requirement_spec(
        "REQ-10",
        "Password Rule",
        "As a customer, I must provide a required password length 8-64 characters.",
    )
    assert "Customer" in parsed.actors
    assert parsed.required_mentions is True
    assert len(parsed.constraints) == 1
    assert (parsed.constraints[0].min_val, parsed.constraints[0].max_val) == (8, 64)

    bva = generate_boundary_cases(parsed)
    labels = [c.title for c in bva]
    assert any("7" in lbl for lbl in labels)
    assert any("8" in lbl for lbl in labels)
    assert any("64" in lbl for lbl in labels)
    assert any("65" in lbl for lbl in labels)
    assert all(c.requirement_refs == ["REQ-10"] for c in bva)
    assert all(c.provenance == "deterministic" for c in bva)

    # No explicit constraint => ZERO invented boundary cases
    no_bounds = parse_requirement_spec("REQ-11", "Note", "User can save a note (TBD).")
    assert generate_boundary_cases(no_bounds) == []
    assert "TBD" in no_bounds.ambiguities


@pytest.mark.unit
def test_state_transitions_decision_table_and_pairwise() -> None:
    parsed = parse_requirement_spec(
        "REQ-20",
        "Order Lifecycle",
        "Order moves Draft -> Placed -> Paid.",
    )
    st = generate_state_transitions(parsed)
    assert any("Draft -> Placed" in c.title and c.polarity == "positive" for c in st)
    assert any("Placed -> Paid" in c.title and c.polarity == "positive" for c in st)
    assert any(c.polarity == "negative" and c.unanswered_questions for c in st)

    dt = generate_decision_table(
        "REQ-21", "Checkout", ["Cart non-empty", "Address valid", "Stock available"]
    )
    assert len(dt) == 8
    assert dt[0]["expected_outcome"] == "allow_candidate"
    assert dt[-1]["needs_human_confirmation"] is True

    dims = {
        "browser": ["chromium", "mobile_390"],
        "auth": ["anon", "staging"],
        "lang": ["en", "ta"],
    }
    pw = generate_pairwise_matrix(dims)
    # Full Cartesian product is 8; pairwise should cover every pair in <= 6 rows!
    assert 4 <= len(pw) <= 6
    covered = set()
    for row in pw:
        keys = list(dims.keys())
        for i in range(len(keys)):
            for j in range(i + 1, len(keys)):
                covered.add(((keys[i], row[keys[i]]), (keys[j], row[keys[j]])))
    assert len(covered) == 12  # 3 pairs of dimensions * (2*2) values


@pytest.mark.unit
def test_generate_deterministic_cases_has_required_provenance_and_refs() -> None:
    cases = generate_deterministic_cases(
        req_id="REQ-99",
        title="Cart Quantity",
        text="As a shopper, quantity must be between 1 and 99.",
        max_cases=10,
    )
    assert len(cases) >= 4
    for c in cases:
        d = c.to_dict()
        assert d["requirement_refs"] == ["REQ-99"]
        assert d["steps"]
        assert d["provenance"] == "deterministic"
        assert d["confidence"] in {"deterministic_high", "needs_clarification"}
