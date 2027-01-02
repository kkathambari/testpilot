"""Phase 2 security regression tests: secret detection, redaction, false positives, logs, CI gates."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from app.policy.redaction import (
    SanitizingLogFilter,
    configure_custom_redaction_patterns,
    redact_for_export,
    redact_mapping,
    redact_text,
)

ROOT = Path(__file__).resolve().parent.parent.parent


@pytest.mark.unit
def test_secret_detection_and_private_key_redaction() -> None:
    sample = (
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcDEF123456 "
        "api_key=mysecretvalue12345 "
        "-----BEGIN PRIVATE KEY-----\nMIIEvgIBADANBgkqhkiG9w0BAQEF\n-----END PRIVATE KEY-----"
    )
    cleaned = redact_text(sample)
    assert "eyJhbGciOiJIUzI1NiJ9" not in cleaned
    assert "mysecretvalue12345" not in cleaned
    assert "MIIEvgIBADANBgkqhkiG9w0BAQEF" not in cleaned
    assert "[REDACTED_PRIVATE_KEY]" in cleaned
    assert "[REDACTED_KEY]" in cleaned

    mapped = redact_mapping(
        {"user": "qa", "authorization": "Bearer abc123def456", "nested": {"password": "pw123"}}
    )
    assert mapped["user"] == "qa"
    assert mapped["authorization"] == "[REDACTED]"
    assert mapped["nested"]["password"] == "[REDACTED]"


@pytest.mark.unit
def test_redaction_false_positive_handling_preserves_normal_qa_data() -> None:
    normal = "வணக்கம் — Order ORD-1001 total ₹149.50 at https://example.test/orders/1001?page=2"
    assert redact_text(normal) == normal
    assert redact_for_export(normal) == normal
    # Formula injection escaped safely
    assert redact_for_export("=SUM(A1:A2)").startswith("'=SUM")


@pytest.mark.unit
def test_sanitizing_log_filter_strips_secrets_and_custom_patterns() -> None:
    configure_custom_redaction_patterns([r"CUSTTOK-[0-9]{6}"])
    try:
        flt = SanitizingLogFilter()
        rec = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="Header api_key=hidden99999 custom=CUSTTOK-123456",
            args=(),
            exc_info=None,
        )
        assert flt.filter(rec) is True
        assert "hidden99999" not in rec.msg
        assert "CUSTTOK-123456" not in rec.msg
        assert "[REDACTED_CUSTOM]" in rec.msg
    finally:
        configure_custom_redaction_patterns([])


@pytest.mark.unit
def test_ci_workflow_enforces_bandit_pip_audit_and_gitleaks() -> None:
    ci_path = ROOT / ".github" / "workflows" / "ci.yml"
    text = ci_path.read_text(encoding="utf-8")
    assert "continue-on-error: true" not in text
    assert "bandit -r app -ll -q" in text
    assert "pip-audit --desc --ignore-vuln CVE-2026-137940" in text
    assert "gitleaks" in text
    assert "--redact" in text
    assert "--exit-code 1" in text
    assert "fetch-depth: 0" in text
    assert (ROOT / ".gitleaks.toml").exists()
