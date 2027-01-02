"""Regression tests for Phase 1 P2 usability & maintenance fixes (D-08..D-11)."""

from __future__ import annotations

import pytest
from app.inspections.taxonomy import DefectCategory, classify_rule_to_category
from app.inspections.ui_rules import run_layout_rules
from app.policy.memory import evaluate_memory_status, get_memory_snapshot
from PIL import Image
from ui.bugs_helpers import format_model_label, resolve_bugs_ui_state


@pytest.mark.unit
def test_d08_bugs_page_tab_order_for_disabled_unavailable_and_enabled_ai() -> None:
    """D-08: Manual Bug Entry must be the default tab when AI is disabled or unavailable."""
    st_dis, tabs_dis, msg_dis = resolve_bugs_ui_state({"provider": "disabled", "model": ""})
    assert st_dis == "disabled"
    assert tabs_dis[0] == "Manual Bug Entry"
    assert tabs_dis[-1] == "AI-Assisted Draft"
    assert "disabled" in msg_dis.lower()

    st_unavail, tabs_unavail, msg_unavail = resolve_bugs_ui_state(
        {
            "provider": "ollama",
            "reachable": False,
            "model_installed": False,
            "model": "",
            "message": "Connection refused",
        }
    )
    assert st_unavail == "unavailable"
    assert tabs_unavail[0] == "Manual Bug Entry"
    assert "(none)" in msg_unavail

    st_en, tabs_en, msg_en = resolve_bugs_ui_state(
        {
            "provider": "ollama",
            "reachable": True,
            "model_installed": True,
            "model": "qwen2.5:1.5b",
        }
    )
    assert st_en == "enabled"
    assert tabs_en[0] == "AI-Assisted Draft"
    assert "EXPERIMENTAL" in msg_en

    st_mock, tabs_mock, msg_mock = resolve_bugs_ui_state({"provider": "mock", "model": "mock-v1"})
    assert st_mock == "enabled"
    assert "MOCK" in msg_mock


@pytest.mark.unit
def test_d09_missing_label_classified_as_accessibility_finding() -> None:
    """D-09: Missing form labels must carry category='accessibility_finding' everywhere."""
    flawed = run_layout_rules(
        {
            "viewport_width": 1440,
            "viewport_height": 900,
            "scroll_width": 1440,
            "client_width": 1440,
            "unlabeled_inputs": [
                {
                    "tag": "input",
                    "type": "text",
                    "name": "tax_id",
                    "selector": "input[name='tax_id']",
                }
            ],
        },
        route="/register",
    )
    assert len(flawed) == 1
    assert flawed[0].rule_id == "a11y.missing_label"
    assert flawed[0].category == "accessibility_finding"
    assert flawed[0].suspected_severity == "Low"
    assert classify_rule_to_category(flawed[0].rule_id) == DefectCategory.ACCESSIBILITY_FINDING

    # Associated labels / aria-label / valid accessible naming produce zero missing-label findings
    clean = run_layout_rules(
        {
            "viewport_width": 1440,
            "viewport_height": 900,
            "scroll_width": 1440,
            "client_width": 1440,
            "unlabeled_inputs": [],
        },
        route="/register",
    )
    assert clean == []


@pytest.mark.unit
def test_d10_model_label_and_monitoring_only_memory_messages() -> None:
    """D-10: Blank model renders '(none)'; monitoring-only differs from enforced shutdown."""
    assert format_model_label("") == "(none)"
    assert format_model_label("   ") == "(none)"
    assert format_model_label(None) == "(none)"
    assert format_model_label("qwen2.5:1.5b") == "qwen2.5:1.5b"

    s_enf, m_enf = evaluate_memory_status(96, shutdown_pct=95, enforced=True)
    assert s_enf == "shutdown"
    assert "closed gracefully" in m_enf.lower()

    s_mon, m_mon = evaluate_memory_status(96, shutdown_pct=95, enforced=False)
    assert s_mon == "shutdown"
    assert "monitoring-only" in m_mon.lower()
    assert "not automatically closed" in m_mon.lower()

    sp_enf, mp_enf = evaluate_memory_status(91, suspend_pct=90, shutdown_pct=95, enforced=True)
    assert sp_enf == "suspend"
    assert "suspended" in mp_enf.lower()

    sp_mon, mp_mon = evaluate_memory_status(91, suspend_pct=90, shutdown_pct=95, enforced=False)
    assert sp_mon == "suspend"
    assert "not automatically suspended" in mp_mon.lower()

    snap_mon = get_memory_snapshot(
        warn_pct=85,
        suspend_pct=90,
        shutdown_pct=95,
        enforced=False,
        telemetry_override={"used_pct": 97, "total_gb": 8.0, "used_gb": 7.76, "avail_gb": 0.24},
    )
    assert "not automatically closed" in snap_mon.message.lower()


@pytest.mark.unit
def test_d11_pillow_get_flattened_data_preserves_pixel_behavior() -> None:
    """D-11: Verify Pillow's get_flattened_data() yields exact RGB pixel tuples without deprecation."""
    import warnings

    img = Image.new("RGB", (4, 4), (10, 20, 30))
    img.putpixel((2, 3), (255, 0, 128))
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", DeprecationWarning)
        pixels = list(img.get_flattened_data())
    assert not [w for w in caught if issubclass(w.category, DeprecationWarning)]
    assert len(pixels) == 16
    assert (255, 0, 128) in pixels
    assert pixels.count((10, 20, 30)) == 15
