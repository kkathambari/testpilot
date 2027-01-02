"""Unit tests for Phase 1 security hardening: SSRF, network policy, redaction & evidence privacy."""

from __future__ import annotations

import io
import logging
from pathlib import Path

import pytest
from app.domain.enums import PolicyDeniedError
from app.evidence.storage import secure_delete_file, write_bytes_atomic
from app.policy.network_policy import NetworkPolicyMode, evaluate_browser_request
from app.policy.redaction import (
    SanitizingLogFilter,
    configure_custom_redaction_patterns,
    redact_for_export,
    redact_headers,
    redact_html_evidence,
    redact_mapping,
    redact_text,
    redact_url_query,
)
from app.policy.ssrf import validate_url_safety
from app.runners.contracts import ActionPlan, LocatorSpec, WebActionStep, export_playwright_python
from app.runners.policy_adapter import is_url_in_scope, validate_browser_environment
from app.runners.screenshot_privacy import (
    apply_manual_masks,
    estimate_sensitive_evidence_warnings,
    is_auth_like_route,
)
from PIL import Image


@pytest.mark.unit
@pytest.mark.parametrize(
    "bad_url",
    [
        "file:///etc/passwd",
        "gopher://127.0.0.1:6379/_INFO",
        "ftp://example.com/file",
        "javascript:alert(1)",
        "data:text/html,<h1>x</h1>",
        "http://user:pass@127.0.0.1:9001/login",
        "http://169.254.169.254/latest/meta-data/",
        "http://169.254.170.2/v2/credentials",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://[fd00:ec2::254]/latest/meta-data/",
        "http://[::ffff:169.254.169.254]/latest/meta-data/",
        "http://2130706433/admin",
        "http://0x7f000001/admin",
        "http://0177.0.0.1/admin",
        "http://127.1/admin",
        "http://0.0.0.0:8000/",
        "http://[::]/",
        "http://%31%32%37.0.0.1:9001/",
        "https://example.com/app/../../etc/passwd",
        "https://example.com/app/%2e%2e/secret",
        "https://example.com/app/%252e%252e/secret",
        "https://example.com\\@evil.com/path",
        "https://example.com/a\r\nX-Injected: 1",
    ],
)
def test_ssrf_blocks_all_unsafe_urls(bad_url: str) -> None:
    res = validate_url_safety(bad_url, allow_loopback=True, allow_private=True)
    assert res.safe is False, f"Expected blocked URL: {bad_url}"


@pytest.mark.unit
def test_ssrf_allows_explicit_local_and_rejects_unapproved_private() -> None:
    # Unapproved loopback / private blocked by default
    assert validate_url_safety("http://127.0.0.1:9001/app").safe is False
    assert validate_url_safety("http://localhost:9001/app").safe is False
    assert validate_url_safety("http://10.0.0.5/internal").safe is False
    assert validate_url_safety("http://192.168.1.10/admin").safe is False
    assert validate_url_safety("http://172.16.0.9/api").safe is False

    # Explicit local dev allowed when opted in
    ok_local = validate_url_safety("http://127.0.0.1:9001/app", allow_loopback=True)
    assert ok_local.safe is True
    assert ok_local.normalized_origin == "http://127.0.0.1:9001"

    # Cloud metadata ALWAYS blocked even when loopback+private are allowed
    assert (
        validate_url_safety(
            "http://169.254.169.254/latest/meta-data/", allow_loopback=True, allow_private=True
        ).safe
        is False
    )

    # Policy adapter allows only exact allowlisted loopback origin
    assert is_url_in_scope(
        "http://127.0.0.1:9001/orders",
        allowed_origins=["http://127.0.0.1:9001"],
        allowed_paths=["/orders"],
    )
    assert not is_url_in_scope(
        "http://127.0.0.1:8000/api/v1/health",
        allowed_origins=["http://127.0.0.1:9001"],
    )
    assert not is_url_in_scope(
        "http://127.0.0.1:9001/orders/../admin",
        allowed_origins=["http://127.0.0.1:9001"],
    )

    # Staging environment rejects loopback
    with pytest.raises(PolicyDeniedError):
        validate_browser_environment("staging", "http://127.0.0.1:9001/login")


@pytest.mark.unit
def test_network_policy_separates_readonly_and_mutation_modes() -> None:
    origins = ["http://127.0.0.1:9001"]

    # Read-only discovery allows GET/HEAD/OPTIONS
    for meth in ("GET", "HEAD", "OPTIONS"):
        d = evaluate_browser_request(
            mode=NetworkPolicyMode.READONLY_DISCOVERY,
            url="http://127.0.0.1:9001/items",
            method=meth,
            allowed_origins=origins,
        )
        assert d.allowed is True

    # Read-only discovery blocks POST, PUT, PATCH, DELETE, beacons, WS, GraphQL mutations
    for meth in ("POST", "PUT", "PATCH", "DELETE"):
        d = evaluate_browser_request(
            mode=NetworkPolicyMode.READONLY_DISCOVERY,
            url="http://127.0.0.1:9001/items",
            method=meth,
            allowed_origins=origins,
        )
        assert d.allowed is False
        assert d.event_kind == "policy_blocked"

    gql_post = evaluate_browser_request(
        mode=NetworkPolicyMode.READONLY_DISCOVERY,
        url="http://127.0.0.1:9001/graphql",
        method="POST",
        post_data='{"query":"mutation DeleteUser { deleteUser(id: 1) { ok } }"}',
        allowed_origins=origins,
    )
    assert gql_post.allowed is False
    assert "GraphQL mutation" in gql_post.reason

    gql_get = evaluate_browser_request(
        mode=NetworkPolicyMode.READONLY_DISCOVERY,
        url="http://127.0.0.1:9001/graphql?query=mutation%20Drop%20%7B%20x%20%7D",
        method="GET",
        allowed_origins=origins,
    )
    assert gql_get.allowed is False

    ws_dec = evaluate_browser_request(
        mode=NetworkPolicyMode.READONLY_DISCOVERY,
        url="ws://127.0.0.1:9001/live",
        method="GET",
        allowed_origins=origins,
    )
    assert ws_dec.allowed is False
    assert ws_dec.event_kind == "policy_blocked"

    beacon = evaluate_browser_request(
        mode=NetworkPolicyMode.READONLY_INSPECTION,
        url="http://127.0.0.1:9001/telemetry",
        method="GET",
        resource_type="ping",
        allowed_origins=origins,
    )
    assert beacon.allowed is False

    form_sub = evaluate_browser_request(
        mode=NetworkPolicyMode.READONLY_DISCOVERY,
        url="http://127.0.0.1:9001/save",
        method="GET",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        allowed_origins=origins,
    )
    assert form_sub.allowed is False

    # Authorized mutation allows in-scope POST, still blocks out-of-scope & unsafe schemes
    mut_ok = evaluate_browser_request(
        mode=NetworkPolicyMode.AUTHORIZED_MUTATION,
        url="http://127.0.0.1:9001/orders",
        method="POST",
        allowed_origins=origins,
    )
    assert mut_ok.allowed is True

    mut_oob = evaluate_browser_request(
        mode=NetworkPolicyMode.AUTHORIZED_MUTATION,
        url="https://evil.example/steal",
        method="POST",
        allowed_origins=origins,
    )
    assert mut_oob.allowed is False
    assert mut_oob.event_kind == "scope_blocked"

    # Fail closed on broken input object
    broken = evaluate_browser_request(
        mode=NetworkPolicyMode.READONLY_DISCOVERY,
        url="http://127.0.0.1:9001/ok",
        method="GET",
        allowed_origins=None,  # type: ignore[arg-type]
    )
    assert broken.allowed is False
    assert broken.event_kind == "policy_blocked"


@pytest.mark.unit
def test_centralized_redaction_and_log_filter() -> None:
    canary = "CANARY_SUPER_SECRET_987654"
    jwt = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc123def456ghi789"
    raw = f"Authorization: Bearer {canary} jwt={jwt} api_key=MY_KEY_123456 password=MySecretPass!"
    cleaned = redact_text(raw, secret_values=[canary])
    assert canary not in cleaned
    assert jwt not in cleaned
    assert "MY_KEY_123456" not in cleaned
    assert "MySecretPass!" not in cleaned

    # Custom configurable pattern
    try:
        configure_custom_redaction_patterns([r"EMP-\d{6}", r"[invalid("])
        assert "EMP-123456" not in redact_text("operator EMP-123456 signed in")
    finally:
        configure_custom_redaction_patterns([])

    # URL query redaction
    q_clean = redact_url_query("https://staging.example/cb?token=secret123&page=2&api_key=abc999")
    assert "secret123" not in q_clean
    assert "abc999" not in q_clean
    assert "page=2" in q_clean

    # Headers & HTML redaction
    hdr = redact_headers(
        {"Authorization": f"Bearer {canary}", "X-Custom": f"ok {canary}"}, secret_values=[canary]
    )
    assert hdr["Authorization"] == "[REDACTED]"
    assert canary not in hdr["X-Custom"]

    html = '<input type="password" name="pw" value="Hunter22!" /><input name="csrf_token" value="tok_xyz99" />'
    html_clean = redact_html_evidence(html)
    assert "Hunter22!" not in html_clean
    assert "tok_xyz99" not in html_clean

    # Nested mapping
    mapped = redact_mapping(
        {"user": "qa", "nested": {"cookie": "sid=abc", "note": f"leaked {canary}"}},
        secret_values=[canary],
    )
    assert mapped["nested"]["cookie"] == "[REDACTED]"
    assert canary not in mapped["nested"]["note"]

    # Export combines redaction + formula escaping
    exp = redact_for_export(f"=SUM(1,2) Bearer {canary}")
    assert exp.startswith("'=")
    assert canary not in exp

    # Log filter scrubs secrets before emit
    filt = SanitizingLogFilter()
    rec = logging.LogRecord("test", logging.INFO, "", 1, "Token was Bearer %s", (canary,), None)
    assert filt.filter(rec) is True
    assert canary not in rec.getMessage()


@pytest.mark.unit
def test_screenshot_privacy_helpers_and_secure_delete(tmp_path: Path) -> None:
    assert is_auth_like_route("https://app.example/admin/login") is True
    assert is_auth_like_route("https://app.example/checkout") is True
    assert is_auth_like_route("https://app.example/catalog/books") is False

    img = Image.new("RGB", (40, 40), (255, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    masked = apply_manual_masks(buf.getvalue(), [(0, 0, 20, 20)], color="#000000")
    out_img = Image.open(io.BytesIO(masked)).convert("RGB")
    assert out_img.getpixel((5, 5)) == (0, 0, 0)
    assert out_img.getpixel((30, 30)) == (255, 0, 0)

    warns = estimate_sensitive_evidence_warnings(
        url="https://app.example/login",
        masked_count=1,
        mask_enabled=True,
        visible_text_sample="Enter password:",
    )
    assert any("authentication" in w.lower() for w in warns)
    assert any("limitation" in w.lower() for w in warns)

    # Best-effort secure delete
    key, _sha = write_bytes_atomic(tmp_path, "proj1", "png", b"SECRET_IMAGE_BYTES" * 10)
    assert secure_delete_file(tmp_path, key) is True
    assert not (tmp_path / key).exists()
    assert secure_delete_file(tmp_path, key) is False


@pytest.mark.unit
def test_playwright_export_imports_os_when_secret_ref_present() -> None:
    plan = ActionPlan(
        name="Secret fill",
        steps=[
            WebActionStep(action="navigate", path="/login"),
            WebActionStep(
                action="fill",
                locator=LocatorSpec(by="css", value="input[name=pw]"),
                secret_ref="TEST_PW",
            ),
        ],
        allow_mutations=True,
    )
    py_code = export_playwright_python(plan)
    assert "import os" in py_code
    assert "os.environ['TEST_PW']" in py_code
