"""Unit tests for Phase 4 unified defect taxonomy, multilingual text rules & accessibility checks."""

from __future__ import annotations

import pytest
from app.inspections.accessibility import AUTOMATED_A11Y_DISCLAIMER, run_a11y_rules
from app.inspections.taxonomy import (
    DefectCategory,
    FindingConfidence,
    FindingSeverity,
    StandardizedFindingRecord,
    classify_rule_to_category,
    normalize_confidence,
    normalize_severity,
)
from app.inspections.text_rules import run_text_rules


@pytest.mark.unit
def test_defect_taxonomy_separates_severity_and_confidence() -> None:
    assert classify_rule_to_category("text.stray_symbol") == DefectCategory.TEXT_DEFECT
    assert classify_rule_to_category("a11y.missing_label") == DefectCategory.ACCESSIBILITY_FINDING
    assert (
        classify_rule_to_category("layout.horizontal_overflow") == DefectCategory.RESPONSIVE_DEFECT
    )
    assert classify_rule_to_category("layout.broken_image") == DefectCategory.VISUAL_DEFECT
    assert classify_rule_to_category("visual.diff") == DefectCategory.VISUAL_DEFECT
    assert classify_rule_to_category("input.max_length") == DefectCategory.INPUT_VALIDATION_DEFECT
    assert classify_rule_to_category("api.status_eq") == DefectCategory.API_DEFECT
    assert classify_rule_to_category("workflow.redirect") == DefectCategory.WORKFLOW_INCONSISTENCY
    assert classify_rule_to_category("timeout.step") == DefectCategory.INFRASTRUCTURE_FAILURE

    rec = StandardizedFindingRecord(
        finding_id="FND-001",
        title="Possible stray symbol",
        category=DefectCategory.TEXT_DEFECT,
        severity=normalize_severity("Low"),
        confidence=normalize_confidence("candidate"),
        evidence_ref="obs-1",
        expected_behavior=None,
        actual_behavior="Label has trailing '*'",
        repro_steps=["Open page"],
        environment="local",
        timestamp_iso="2026-12-31T00:00:00Z",
        source_rule="text.stray_symbol",
    )
    assert rec.severity == FindingSeverity.LOW
    assert rec.confidence == FindingConfidence.CANDIDATE
    assert rec.to_dict()["category"] == "text_defect"


@pytest.mark.unit
def test_text_rules_preserve_tamil_currency_brands_and_ids() -> None:
    clean_items = [
        {"text": "வாடிக்கையாளர் பெயர் — ₹1,250.00", "location": "label", "selector": "label"},
        {"text": "Order #4021 placed via GitHub & PayPal", "location": "p", "selector": "p"},
        {"text": "FastAPI + SQLite OpenAPI status: OK", "location": "span", "selector": "span"},
    ]
    assert run_text_rules(clean_items, route="/orders") == []

    # Real defects still caught
    flawed = [
        {"text": "Reference|Code", "location": "label", "selector": "label.ref"},
        {"text": "Click submt to to continue", "location": "button", "selector": "button.go"},
    ]
    hits = run_text_rules(flawed, route="/orders")
    rule_ids = {h.rule_id for h in hits}
    assert "text.stray_symbol" in rule_ids
    assert "text.possible_typo" in rule_ids
    assert "text.duplicate_word" in rule_ids


@pytest.mark.unit
def test_accessibility_checks_and_wcag_disclaimer() -> None:
    assert "do NOT guarantee full WCAG" in AUTOMATED_A11Y_DISCLAIMER
    snap = {
        "html_lang": "",
        "images": [
            {"src": "/logo.png", "alt": None, "selector": "img.logo"},
            {"src": "/deco.png", "alt": "", "selector": "img.deco"},
        ],
        "interactive_controls": [
            {"tag": "button", "accessible_name": "", "selector": "button.icon-only"},
            {"tag": "a", "accessible_name": "Orders", "selector": "a.orders"},
        ],
        "headings": [
            {"level": 1, "text": "Home", "selector": "h1"},
            {"level": 3, "text": "Sub", "selector": "h3"},
        ],
        "duplicate_ids": ["email"],
        "aria_roles": [{"role": "notarole", "selector": "div.bad"}],
    }
    findings = run_a11y_rules(snap, route="/home")
    ids = {f.rule_id for f in findings}
    assert ids == {
        "a11y.missing_lang",
        "a11y.img_missing_alt",
        "a11y.missing_accessible_name",
        "a11y.heading_level_skip",
        "a11y.duplicate_id",
        "a11y.invalid_aria_role",
    }
