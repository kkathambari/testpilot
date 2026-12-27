"""Deterministic rendered-text anomaly rules preserving Tamil/Unicode/currency (SRS v2.0 P3-01, P3-02)."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any

# Stray/repeated symbol patterns (excludes legitimate currencies, Tamil script, degree, TM/R/C).
_REPEATED_PUNCT_RE = re.compile(r"([!?@#$%^*_=~]{2,})")
_STRAY_TRAILING_SYM_RE = re.compile(r"\b[A-Za-z0-9][A-Za-z0-9 _-]{1,60}[@#$^~`\\|]{1,}\b|[A-Za-z]{2,}[@#$^~`\\|]{1,}")
_REPLACEMENT_CHAR_RE = re.compile(r"\uFFFD")
_REPEATED_SPACE_RE = re.compile(r" {2,}")
_REPEATED_WORD_RE = re.compile(r"\b([A-Za-z]{2,})\s+\1\b", re.IGNORECASE)


@dataclass(frozen=True)
class TextFindingCandidate:
    rule_id: str
    rule_version: str
    category: str
    title: str
    excerpt: str
    detail: str
    location: str
    fingerprint: str
    suspected_severity: str = "Low"


def _fp(rule_id: str, route: str, excerpt: str) -> str:
    raw = f"{rule_id}|{route}|{excerpt.strip().lower()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def run_text_rules(
    text_items: list[dict[str, str]],
    *,
    route: str = "",
    allowlisted_terms: list[str] | None = None,
    ignored_patterns: list[str] | None = None,
    preferred_terms: dict[str, str] | None = None,
) -> list[TextFindingCandidate]:
    """Scan rendered visible text excerpts for anomalies without penalizing valid Unicode/Tamil.

    Each item in text_items has: {"text": str, "role": str, "location": str}.
    """
    allowed_set = {t.strip().lower() for t in (allowlisted_terms or []) if t.strip()}
    ignore_res: list[re.Pattern[str]] = []
    for pat in ignored_patterns or []:
        try:
            ignore_res.append(re.compile(pat))
        except re.error:
            continue

    findings: list[TextFindingCandidate] = []
    seen_fps: set[str] = set()

    def _emit(rule_id: str, title: str, excerpt: str, detail: str, loc: str, sev: str = "Low") -> None:
        if excerpt.strip().lower() in allowed_set:
            return
        if any(rx.search(excerpt) for rx in ignore_res):
            return
        fp = _fp(rule_id, route, excerpt)
        if fp in seen_fps:
            return
        seen_fps.add(fp)
        findings.append(
            TextFindingCandidate(
                rule_id=rule_id,
                rule_version="1.0",
                category="ui_text_candidate",
                title=title,
                excerpt=excerpt[:200],
                detail=detail,
                location=loc,
                fingerprint=fp,
                suspected_severity=sev,
            )
        )

    for item in text_items:
        raw_text = str(item.get("text") or "")
        if not raw_text.strip():
            continue
        loc = str(item.get("location") or item.get("role") or "page")

        # 1) Unicode replacement character U+FFFD
        if _REPLACEMENT_CHAR_RE.search(raw_text):
            _emit(
                "text.replacement_char",
                "Encoding/replacement character (U+FFFD) visible",
                raw_text.strip()[:120],
                "Contains visible U+FFFD replacement character indicating possible encoding corruption.",
                loc,
                sev="Medium",
            )

        # 2) Repeated punctuation (!!, @@, ??, etc.)
        for m in _REPEATED_PUNCT_RE.finditer(raw_text):
            token = m.group(1)
            # Suppress exact allowlisted full label too
            if raw_text.strip().lower() in allowed_set:
                continue
            _emit(
                "text.repeated_punctuation",
                f"Repeated punctuation/symbol '{token}'",
                raw_text.strip()[:120],
                f"Matched repeated symbol sequence '{token}' (code points: "
                f"{', '.join(f'U+{ord(c):04X}' for c in token[:6])}).",
                loc,
            )

        # 3) Stray trailing/embedded symbols like Save@@ or Order Details@
        for m in _STRAY_TRAILING_SYM_RE.finditer(raw_text):
            snippet = m.group(0).strip()
            if raw_text.strip().lower() in allowed_set:
                continue
            # Avoid duplicating exact repeated_punctuation finding for same text when identical
            if _REPEATED_PUNCT_RE.search(snippet):
                continue
            _emit(
                "text.stray_symbol",
                f"Possible stray symbol in '{snippet}'",
                snippet,
                f"Visible label contains unusual symbol sequence in '{snippet}'.",
                loc,
            )

        # 4) Repeated internal whitespace (skip leading/trailing normalization)
        if _REPEATED_SPACE_RE.search(raw_text.strip()):
            _emit(
                "text.repeated_whitespace",
                "Repeated consecutive spaces detected",
                raw_text.strip()[:120],
                "Visible text contains two or more consecutive spaces.",
                loc,
            )

        # 5) Consecutive duplicated ASCII words (e.g. "the the")
        for m in _REPEATED_WORD_RE.finditer(raw_text):
            _emit(
                "text.duplicate_word",
                f"Duplicate consecutive word '{m.group(0)}'",
                m.group(0),
                "Same word appears twice consecutively in rendered text.",
                loc,
            )

        # 6) Project terminology preference check (optional dictionary)
        for bad_term, preferred in (preferred_terms or {}).items():
            if bad_term and re.search(rf"\b{re.escape(bad_term)}\b", raw_text, re.IGNORECASE):
                _emit(
                    "text.terminology_preference",
                    f"Terminology: '{bad_term}' (preferred: '{preferred}')",
                    raw_text.strip()[:120],
                    f"Project glossary prefers '{preferred}' over '{bad_term}'.",
                    loc,
                )

    return findings


def to_dict_list(items: list[TextFindingCandidate]) -> list[dict[str, Any]]:
    return [
        {
            "rule_id": f.rule_id,
            "rule_version": f.rule_version,
            "category": f.category,
            "title": f.title,
            "excerpt": f.excerpt,
            "detail": f.detail,
            "location": f.location,
            "fingerprint": f.fingerprint,
            "suspected_severity": f.suspected_severity,
        }
        for f in items
    ]
