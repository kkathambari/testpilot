"""Unit tests for SRS v2.0 Phase 3 deterministic inspection modules (P3-01..P3-08)."""

from __future__ import annotations

import io

import pytest
from app.inspections.input_cases import generate_field_matrix, serialize_field_matrix
from app.inspections.text_rules import run_text_rules, to_dict_list
from app.inspections.ui_rules import run_layout_rules
from app.inspections.visual_diff import compare_screenshots
from app.runners.ui_runner import run_field_validation_matrix
from PIL import Image, ImageDraw


def _make_png(
    size: tuple[int, int], bg: tuple[int, int, int], rect: tuple[int, int, int, int] | None = None
) -> bytes:
    img = Image.new("RGB", size, bg)
    if rect is not None:
        ImageDraw.Draw(img).rectangle(rect, fill=(220, 40, 40))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_text_rules_detect_anomalies_and_preserve_tamil_currency_trademark() -> None:
    items = [
        {"text": "Order Details@@", "role": "h1", "location": "h1"},
        {"text": "Submit!!", "role": "button", "location": "button"},
        {"text": "Save@", "role": "button", "location": "button#save"},
        {"text": "Pending\ufffd status", "role": "p", "location": "p"},
        {"text": "Two  spaces here", "role": "p", "location": "p"},
        {"text": "Select the the item", "role": "p", "location": "p"},
        {"text": "Please signin now", "role": "p", "location": "p"},
        {"text": "வணக்கம் வாடிக்கையாளர் — Price ₹100 · SampleShop™", "role": "p", "location": "p"},
    ]
    res = run_text_rules(
        items,
        route="/ui-showcase",
        preferred_terms={"signin": "Sign in"},
    )
    rule_ids = {f.rule_id for f in res}
    assert "text.repeated_punctuation" in rule_ids
    assert "text.stray_symbol" in rule_ids
    assert "text.replacement_char" in rule_ids
    assert "text.repeated_whitespace" in rule_ids
    assert "text.duplicate_word" in rule_ids
    assert "text.terminology_preference" in rule_ids

    # Tamil / currency / trademark sentence MUST NOT trigger any finding
    assert not any(
        "வணக்கம்" in f.excerpt or "₹100" in f.excerpt or "SampleShop™" in f.excerpt for f in res
    )

    # Serialization helper works cleanly
    as_dicts = to_dict_list(res)
    assert len(as_dicts) == len(res)
    assert all("fingerprint" in d for d in as_dicts)


def test_text_rules_allowlist_and_ignored_patterns_suppress_candidates() -> None:
    items = [
        {"text": "Order Details@@", "role": "h1", "location": "h1"},
        {"text": "Promo code!!", "role": "span", "location": "span"},
    ]
    res = run_text_rules(
        items,
        route="/promo",
        allowlisted_terms=["Order Details@@"],
        ignored_patterns=[r"Promo code!!"],
    )
    assert res == []


def test_text_rules_handles_invalid_regex_and_blank_entries() -> None:
    items = [
        {"text": "   ", "role": "p", "location": "p"},
        {"text": "Clean label", "role": "p", "location": "p"},
    ]
    res = run_text_rules(items, ignored_patterns=["[invalid-regex"])
    assert res == []


def test_layout_rules_detect_overflow_off_viewport_clipped_broken_img_missing_label() -> None:
    layout = {
        "viewport_width": 390,
        "viewport_height": 844,
        "scroll_width": 540,
        "client_width": 390,
        "off_viewport_controls": [{"tag": "button", "label": "Next", "right": 430}],
        "clipped_elements": [
            {"tag": "div", "text": "Clipped heading", "scrollWidth": 200, "clientWidth": 80}
        ],
        "broken_images": [{"src": "/missing.png", "alt": "Logo"}],
        "unlabeled_inputs": [{"tag": "input", "type": "text", "name": "unlabeled_code"}],
    }
    res = run_layout_rules(layout, route="/ui-showcase")
    ids = {f.rule_id for f in res}
    assert ids == {
        "layout.horizontal_overflow",
        "layout.control_off_viewport",
        "layout.clipped_content",
        "layout.broken_image",
        "a11y.missing_label",
    }
    assert all(f.viewport == "390x844" for f in res)


def test_layout_rules_clean_page_produces_zero_findings() -> None:
    layout = {
        "viewport_width": 1440,
        "viewport_height": 900,
        "scroll_width": 1440,
        "client_width": 1440,
        "off_viewport_controls": [],
        "clipped_elements": [],
        "broken_images": [],
        "unlabeled_inputs": [],
    }
    assert run_layout_rules(layout, route="/clean") == []


def test_visual_diff_match_shift_mask_and_incomparable() -> None:
    base = _make_png((100, 100), (255, 255, 255))
    same = _make_png((100, 100), (255, 255, 255))
    shifted = _make_png((100, 100), (255, 255, 255), rect=(10, 10, 30, 30))
    other_dim = _make_png((120, 80), (255, 255, 255))

    m = compare_screenshots(base, same, tolerance_percent=0.5)
    assert m.comparable is True
    assert m.status == "match"
    assert m.diff_percent == 0.0
    assert m.diff_image_bytes is not None

    d = compare_screenshots(base, shifted, tolerance_percent=0.5)
    assert d.comparable is True
    assert d.status == "diff_detected"
    assert d.diff_percent > 3.0

    masked = compare_screenshots(base, shifted, tolerance_percent=0.5, masks=[(0, 0, 40, 40)])
    assert masked.comparable is True
    assert masked.status == "match"
    assert masked.diff_percent == 0.0

    inc = compare_screenshots(base, other_dim)
    assert inc.comparable is False
    assert inc.status == "incomparable"
    assert inc.diff_image_bytes is None


def test_input_matrix_respects_confirmed_bounds_and_never_invents_limits() -> None:
    num_cases = generate_field_matrix(
        field_name="qty",
        input_type="number",
        required=True,
        min_num=1,
        max_num=100,
        constraint_source="approved_business_rule",
    )
    vals = [c.value for c in num_cases]
    assert "0" in vals and "1" in vals and "100" in vals and "101" in vals

    no_bounds = generate_field_matrix(field_name="notes", input_type="text")
    assert all(c.category != "boundary" for c in no_bounds)
    assert any(c.category == "unicode" and "வாடிக்கையாளர்" in c.value for c in no_bounds)
    assert any(c.category == "symbol" and "₹100" in c.value for c in no_bounds)
    blank = next(c for c in no_bounds if c.category == "blank")
    assert blank.expected_valid is None
    assert blank.expected_source == "unspecified"

    email_cases = generate_field_matrix(field_name="email", input_type="email", required=True)
    assert any(c.category == "format" and c.expected_valid is False for c in email_cases)
    serialized = serialize_field_matrix(email_cases)
    assert len(serialized) == len(email_cases)


def test_field_runner_blocks_allow_submit_by_default() -> None:
    with pytest.raises(ValueError, match="submission is disabled"):
        run_field_validation_matrix(
            url="http://127.0.0.1:9001/orders/create",
            field_selector="#customer_name",
            cases=[],
            allowed_origins=["http://127.0.0.1:9001"],
            allow_submit=True,
        )
