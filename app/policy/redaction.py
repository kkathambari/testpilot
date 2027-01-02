"""Centralized secret/PII redaction, log filter, URL/HTML sanitizer & spreadsheet escaping (Phase 1.4).

Every persistence, logging, export, and AI-prompt boundary should route through this module.
Supports configurable custom sensitive regex patterns without hardcoding secrets.
"""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

# Common secret patterns redacted before LLM context, logs, exports, or DB persistence.
_REDACTION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?i)(bearer\s+)[a-z0-9._\-+/=]{8,}"), r"\1[REDACTED_TOKEN]"),
    (re.compile(r"(?i)(basic\s+)[a-z0-9+/=]{8,}"), r"\1[REDACTED_TOKEN]"),
    (
        re.compile(r"(?i)(api[_-]?key\s*[:=]\s*['\"]?)[a-z0-9._\-+/=]{6,}['\"]?"),
        r"\1[REDACTED_KEY]",
    ),
    (re.compile(r"(?i)(password\s*[:=]\s*['\"]?)[^\s,'\";&]{4,}['\"]?"), r"\1[REDACTED_PASSWORD]"),
    (re.compile(r"(?i)(passwd\s*[:=]\s*['\"]?)[^\s,'\";&]{4,}['\"]?"), r"\1[REDACTED_PASSWORD]"),
    (re.compile(r"(?i)(secret\s*[:=]\s*['\"]?)[^\s,'\";&]{4,}['\"]?"), r"\1[REDACTED_SECRET]"),
    (re.compile(r"(?i)(token\s*[:=]\s*['\"]?)[a-z0-9._\-+/=]{8,}['\"]?"), r"\1[REDACTED_TOKEN]"),
    (
        re.compile(r"(?i)(session[_-]?id\s*[:=]\s*['\"]?)[a-z0-9._\-+/=]{8,}['\"]?"),
        r"\1[REDACTED_SESSION]",
    ),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"\bAIza[0-9A-Za-z\-_]{30,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bsk-[a-zA-Z0-9\-_]{16,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b"), "[REDACTED_GH_TOKEN]"),
    (
        re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
        "[REDACTED_JWT]",
    ),
    (
        re.compile(
            r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----"
            r"[\s\S]*?-----END (?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----"
        ),
        "[REDACTED_PRIVATE_KEY]",
    ),
]

_CUSTOM_LOCK = threading.Lock()
_CUSTOM_PATTERNS: list[tuple[re.Pattern[str], str]] = []

SENSITIVE_KEYS = frozenset(
    {
        "password",
        "passwd",
        "pass",
        "pwd",
        "secret",
        "client_secret",
        "token",
        "access_token",
        "refresh_token",
        "id_token",
        "api_key",
        "apikey",
        "x-api-key",
        "x-auth-token",
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "session",
        "session_id",
        "sessionid",
        "csrf",
        "csrf_token",
        "app_token",
        "private_key",
    }
)

_SENSITIVE_QUERY_KEYS = frozenset(
    {
        "token",
        "access_token",
        "refresh_token",
        "id_token",
        "api_key",
        "apikey",
        "key",
        "password",
        "passwd",
        "pwd",
        "secret",
        "session",
        "session_id",
        "sid",
        "auth",
        "sig",
        "signature",
        "x-amz-signature",
        "x-amz-security-token",
    }
)

_HTML_SECRET_INPUT_RE = re.compile(
    r'(?is)(<input\b[^>]*?(?:type\s*=\s*["\']?password["\']?|name\s*=\s*["\']?[^"\'>\s]*(?:pass|secret|token|csrf|api[_-]?key)[^"\'>\s]*)[^>]*?\bvalue\s*=\s*["\'])([^"\']*)(["\'])'
)

# Prefixes that Excel/LibreOffice interpret as formulas (Section 11, FR-107).
_FORMULA_CHARS = ("=", "+", "-", "@", "\t", "\r", "\n")


def configure_custom_redaction_patterns(patterns: Iterable[str]) -> int:
    """Register additional configurable regex patterns (invalid regexes safely ignored)."""
    compiled: list[tuple[re.Pattern[str], str]] = []
    for raw in patterns:
        pat = (raw or "").strip()
        if not pat:
            continue
        try:
            compiled.append((re.compile(pat), "[REDACTED_CUSTOM]"))
        except re.error:
            continue
    with _CUSTOM_LOCK:
        _CUSTOM_PATTERNS[:] = compiled
    return len(compiled)


def redact_secrets_exact(text: str, secret_values: Iterable[str] | None) -> str:
    """Replace exact runtime secret strings (min length 4) before persistence/logging."""
    if not secret_values:
        return text
    out = text
    for val in secret_values:
        if val and len(val) >= 4:
            out = out.replace(val, "[REDACTED_SECRET]")
    return out


def redact_url_query(url: str) -> str:
    """Redact credential-bearing query parameters while keeping safe route/query structure."""
    if not url or "?" not in url:
        return url
    parsed = urlparse(url)
    if not parsed.query:
        return url
    pairs = parse_qsl(parsed.query, keep_blank_values=True)
    cleaned: list[tuple[str, str]] = []
    changed = False
    for k, v in pairs:
        if k.lower() in _SENSITIVE_QUERY_KEYS or any(
            tok in k.lower() for tok in ("token", "secret", "password", "api_key", "apikey")
        ):
            cleaned.append((k, "[REDACTED]"))
            changed = True
        else:
            cleaned.append((k, v))
    if not changed:
        return url
    return urlunparse(parsed._replace(query=urlencode(cleaned)))


def redact_text(
    text: str,
    *,
    secret_values: Iterable[str] | None = None,
    extra_patterns: Iterable[str] | None = None,
) -> str:
    """Redact exact secrets, known credential/JWT/key regexes, and configurable custom patterns."""
    if not text:
        return text
    result = redact_secrets_exact(text, secret_values)
    for pattern, replacement in _REDACTION_PATTERNS:
        result = pattern.sub(replacement, result)
    with _CUSTOM_LOCK:
        custom_snapshot = list(_CUSTOM_PATTERNS)
    for pattern, replacement in custom_snapshot:
        result = pattern.sub(replacement, result)
    if extra_patterns:
        for raw in extra_patterns:
            try:
                result = re.sub(raw, "[REDACTED_CUSTOM]", result)
            except re.error:
                continue
    return result


def redact_headers(
    headers: Mapping[str, Any],
    *,
    secret_values: Iterable[str] | None = None,
    max_value_len: int = 200,
) -> dict[str, str]:
    """Canonically mask sensitive HTTP headers and redact embedded secret substrings."""
    clean: dict[str, str] = {}
    for k, v in headers.items():
        key = str(k)
        if key.lower() in SENSITIVE_KEYS:
            clean[key] = "[REDACTED]"
        else:
            clean[key] = redact_text(str(v)[:max_value_len], secret_values=secret_values)
    return clean


def redact_html_evidence(html: str, *, secret_values: Iterable[str] | None = None) -> str:
    """Scrub secret input values and credential patterns from HTML evidence excerpts."""
    if not html:
        return html
    scrubbed = _HTML_SECRET_INPUT_RE.sub(r"\1[REDACTED]\3", html)
    return redact_text(scrubbed, secret_values=secret_values)


def redact_mapping(
    data: dict[str, Any],
    *,
    secret_values: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Recursively sanitize dictionaries before logging, persistence, or auditing."""
    cleaned: dict[str, Any] = {}
    for key, value in data.items():
        if str(key).lower() in SENSITIVE_KEYS:
            cleaned[key] = "[REDACTED]"
        elif isinstance(value, dict):
            cleaned[key] = redact_mapping(value, secret_values=secret_values)
        elif isinstance(value, list):
            cleaned[key] = [
                redact_mapping(item, secret_values=secret_values)
                if isinstance(item, dict)
                else (
                    redact_text(item, secret_values=secret_values)
                    if isinstance(item, str)
                    else item
                )
                for item in value
            ]
        elif isinstance(value, str):
            cleaned[key] = redact_text(value, secret_values=secret_values)
        else:
            cleaned[key] = value
    return cleaned


def wrap_untrusted_content(label: str, content: str) -> str:
    """Isolate untrusted source text so model prompts treat it strictly as data."""
    safe_label = re.sub(r"[^a-zA-Z0-9_.:-]", "_", label)[:64]
    sanitized = content.replace("<<<END_UNTRUSTED_DATA", "[ESCAPED_DELIMITER")
    return (
        f"<<<BEGIN_UNTRUSTED_DATA id={safe_label}>>>\n"
        f"{redact_text(sanitized)}\n"
        f"<<<END_UNTRUSTED_DATA id={safe_label}>>>"
    )


def sanitize_spreadsheet_cell(value: Any) -> str:
    """Prevent CSV/XLSX formula injection while preserving display text."""
    if value is None:
        return ""
    text = str(value)
    stripped = text.lstrip(" ")
    if text.startswith(_FORMULA_CHARS) or stripped.startswith(_FORMULA_CHARS):
        return f"'{text}"
    return text


def redact_for_export(value: Any, *, secret_values: Iterable[str] | None = None) -> str:
    """Apply secret redaction FIRST, then CSV/XLSX formula-injection escaping."""
    if value is None:
        return ""
    return sanitize_spreadsheet_cell(redact_text(str(value), secret_values=secret_values))


class SanitizingLogFilter(logging.Filter):
    """Logging filter that scrubs credentials from formatted log messages and exception text."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            redacted = redact_text(rendered)
            if redacted != rendered:
                record.msg = redacted
                record.args = None
            if record.exc_text:
                record.exc_text = redact_text(record.exc_text)
        except Exception:
            record.msg = "[REDACTED_LOG_RECORD_ERROR]"
            record.args = None
        return True
