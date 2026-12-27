"""Secret/PII redaction, prompt-injection delimiting, and spreadsheet sanitization."""

from __future__ import annotations

import re
from typing import Any

# Common secret patterns redacted before LLM context or log/audit persistence.
_REDACTION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?i)(bearer\s+)[a-z0-9._\-+/=]{12,}"), r"\1[REDACTED_TOKEN]"),
    (
        re.compile(r"(?i)(api[_-]?key\s*[:=]\s*['\"]?)[a-z0-9._\-+/=]{8,}['\"]?"),
        r"\1[REDACTED_KEY]",
    ),
    (re.compile(r"(?i)(password\s*[:=]\s*['\"]?)[^\s,'\";]{4,}['\"]?"), r"\1[REDACTED_PASSWORD]"),
    (re.compile(r"(?i)(secret\s*[:=]\s*['\"]?)[^\s,'\";]{4,}['\"]?"), r"\1[REDACTED_SECRET]"),
    (re.compile(r"(?i)(token\s*[:=]\s*['\"]?)[a-z0-9._\-+/=]{8,}['\"]?"), r"\1[REDACTED_TOKEN]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"\bsk-[a-zA-Z0-9]{20,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b"), "[REDACTED_GH_TOKEN]"),
]

_SENSITIVE_KEYS = frozenset(
    {
        "password",
        "passwd",
        "secret",
        "token",
        "api_key",
        "apikey",
        "authorization",
        "cookie",
        "set-cookie",
        "app_token",
    }
)

# Prefixes that Excel/LibreOffice interpret as formulas (Section 11, FR-107).
_FORMULA_CHARS = ("=", "+", "-", "@", "\t", "\r", "\n")


def redact_text(text: str) -> str:
    """Redact common credential/token patterns from untrusted text."""
    result = text
    for pattern, replacement in _REDACTION_PATTERNS:
        result = pattern.sub(replacement, result)
    return result


def redact_mapping(data: dict[str, Any]) -> dict[str, Any]:
    """Recursively sanitize dictionaries before logging/auditing."""
    cleaned: dict[str, Any] = {}
    for key, value in data.items():
        if key.lower() in _SENSITIVE_KEYS:
            cleaned[key] = "[REDACTED]"
        elif isinstance(value, dict):
            cleaned[key] = redact_mapping(value)
        elif isinstance(value, list):
            cleaned[key] = [
                redact_mapping(item)
                if isinstance(item, dict)
                else (redact_text(item) if isinstance(item, str) else item)
                for item in value
            ]
        elif isinstance(value, str):
            cleaned[key] = redact_text(value)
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
