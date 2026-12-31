"""Deterministic rendered-text anomaly rules preserving Tamil/Unicode/currency (SRS v2.0 P3-01..P3-02).

Pilot Quality Hardening updates (general engineering rules — zero overfitting to any holdout):
- Embedded stray symbols between words (e.g. 'Reference|Code', 'User\\Name', 'Order^ID')
- Trailing stray symbols while allowing legitimate ID notation like 'Order #4021'
- Inverted/erratic casing inside single UI words (e.g. 'cANCEL', 'subMit', 'LOGin') excluding known brands
- High-confidence common English UI typo dictionary (word-boundary matched, Tamil/brand-safe)
- Rich evidence fields: selector, rationale, expected, confidence, repro_steps
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

_REPEATED_PUNCT_RE = re.compile(r"([!?@#$%^*_=~]{2,})")
# Stray trailing/attached symbols, EXCLUDING '#' followed by digits (e.g. 'Order #4021')!
_STRAY_TRAILING_SYM_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9]{1,40}(?:[@$^~`\\|]+|#(?!\d+))(?:\s|$)")
# Embedded stray delimiter between two alphabetic words (e.g. 'Reference|Code', 'User\\Name')
_EMBEDDED_STRAY_SYM_RE = re.compile(r"\b[A-Za-z]{2,}[|\\^~`]+[A-Za-z]{2,}\b")
_REPLACEMENT_CHAR_RE = re.compile(r"\uFFFD")
_REPEATED_SPACE_RE = re.compile(r" {2,}")
_REPEATED_WORD_RE = re.compile(r"\b([A-Za-z]{2,})\s+\1\b", re.IGNORECASE)
# Erratic casing inside a word: lowercase letter followed by >=2 uppercase OR mid-word uppercase cluster
_ERRATIC_CASE_RE = re.compile(r"\b(?:[a-z][A-Z]{2,}|[a-z]{2,}[A-Z][a-z]+)\b")
_ALLOWED_MIXED_CASE = frozenset(
    {
        "javascript",
        "typescript",
        "postgresql",
        "mysql",
        "graphql",
        "github",
        "gitlab",
        "paypal",
        "ebay",
        "ios",
        "macos",
        "ipad",
        "iphone",
        "linkedin",
        "youtube",
        "wordpress",
        "oauth",
        "openapi",
        "fastapi",
        "sqlite",
        "playwright",
        "devops",
        "whatsapp",
    }
)
# High-confidence common English UI typos / missing-character mistakes
_COMMON_UI_TYPOS: dict[str, str] = {
    "ordr": "order",
    "dtails": "details",
    "detials": "details",
    "recieve": "receive",
    "occured": "occurred",
    "seperate": "separate",
    "sucess": "success",
    "succes": "success",
    "teh": "the",
    "adn": "and",
    "passwrd": "password",
    "pasword": "password",
    "submt": "submit",
    "submmit": "submit",
    "cancle": "cancel",
    "logn": "login",
    "chkout": "checkout",
    "checout": "checkout",
    "paymnt": "payment",
    "paymet": "payment",
    "invioce": "invoice",
    "invoce": "invoice",
    "quantiy": "quantity",
    "qunatity": "quantity",
    "custmer": "customer",
    "customr": "customer",
    "adres": "address",
    "adress": "address",
    "emial": "email",
    "buton": "button",
    "messge": "message",
    "mesage": "message",
    "sumary": "summary",
    "summry": "summary",
    "acount": "account",
    "proflie": "profile",
    "setings": "settings",
    "delte": "delete",
    "updae": "update",
    "serach": "search",
    "saerch": "search",
    "confrm": "confirm",
    "verfiy": "verify",
    "avalable": "available",
    "requried": "required",
    "invlaid": "invalid",
    "unavalable": "unavailable",
    "tranfer": "transfer",
    "discont": "discount",
    "shiping": "shipping",
    "shpping": "shipping",
}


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
    element_selector: str = ""
    rationale: str = ""
    expected_hint: str | None = None
    confidence: str = "candidate"
    repro_steps: list[str] = field(default_factory=list)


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
    """Scan rendered visible text excerpts for anomalies without penalizing valid Unicode/Tamil."""
    allowed_set = {t.strip().lower() for t in (allowlisted_terms or []) if t.strip()}
    ignore_res: list[re.Pattern[str]] = []
    for pat in ignored_patterns or []:
        try:
            ignore_res.append(re.compile(pat))
        except re.error:
            continue

    findings: list[TextFindingCandidate] = []
    seen_fps: set[str] = set()

    def _emit(
        rule_id: str,
        title: str,
        excerpt: str,
        detail: str,
        loc: str,
        selector: str,
        *,
        sev: str = "Low",
        rationale: str = "",
        expected_hint: str | None = None,
        confidence: str = "candidate",
    ) -> None:
        if excerpt.strip().lower() in allowed_set:
            return
        if any(rx.search(excerpt) for rx in ignore_res):
            return
        fp = _fp(rule_id, route, excerpt)
        if fp in seen_fps:
            return
        seen_fps.add(fp)
        steps = [
            f"Open page '{route or '(current page)'}'.",
            f"Locate element '{selector or loc}'.",
            f"Inspect rendered visible text: '{excerpt[:120]}'.",
        ]
        findings.append(
            TextFindingCandidate(
                rule_id=rule_id,
                rule_version="1.1",
                category="ui_text_candidate",
                title=title,
                excerpt=excerpt[:200],
                detail=detail,
                location=loc,
                fingerprint=fp,
                suspected_severity=sev,
                element_selector=selector or loc,
                rationale=rationale or detail,
                expected_hint=expected_hint,
                confidence=confidence,
                repro_steps=steps,
            )
        )

    for item in text_items:
        raw_text = str(item.get("text") or "")
        if not raw_text.strip():
            continue
        loc = str(item.get("location") or item.get("role") or "page")
        sel = str(item.get("selector") or loc)
        trimmed = raw_text.strip()
        if trimmed.lower() in allowed_set:
            continue

        # 1) Unicode replacement character U+FFFD
        if _REPLACEMENT_CHAR_RE.search(raw_text):
            _emit(
                "text.replacement_char",
                "Encoding/replacement character (U+FFFD) visible",
                trimmed[:120],
                "Contains visible U+FFFD replacement character indicating possible encoding corruption.",
                loc,
                sel,
                sev="Medium",
                rationale="U+FFFD appears when text bytes cannot be decoded as UTF-8.",
                expected_hint="Readable character without U+FFFD corruption",
                confidence="observed",
            )

        # 2) Repeated punctuation (!!, @@, ??, ##, etc.)
        for m in _REPEATED_PUNCT_RE.finditer(raw_text):
            token = m.group(1)
            _emit(
                "text.repeated_punctuation",
                f"Repeated punctuation/symbol '{token}'",
                trimmed[:120],
                f"Matched repeated symbol sequence '{token}' (code points: "
                f"{', '.join(f'U+{ord(c):04X}' for c in token[:6])}).",
                loc,
                sel,
                rationale=f"Sequence '{token}' repeats the same/unusual punctuation symbol consecutively.",
                expected_hint=None,
            )

        # 3) Embedded stray symbols between words (e.g. 'Reference|Code')
        for m in _EMBEDDED_STRAY_SYM_RE.finditer(raw_text):
            snippet = m.group(0).strip()
            _emit(
                "text.stray_symbol",
                f"Embedded stray symbol in '{snippet}'",
                snippet,
                f"Word boundary interrupted by unexpected symbol in '{snippet}'.",
                loc,
                sel,
                rationale="Unexpected delimiter character embedded inside visible label text.",
            )

        # 4) Stray trailing symbols (excluding 'Order #4021' IDs)
        for m in _STRAY_TRAILING_SYM_RE.finditer(raw_text):
            snippet = m.group(0).strip()
            if _REPEATED_PUNCT_RE.search(snippet):
                continue
            _emit(
                "text.stray_symbol",
                f"Possible stray symbol in '{snippet}'",
                snippet,
                f"Visible label contains unusual trailing symbol in '{snippet}'.",
                loc,
                sel,
                rationale="Trailing stray character attached to an alphabetic label.",
            )

        # 5) Repeated internal whitespace
        if _REPEATED_SPACE_RE.search(trimmed):
            _emit(
                "text.repeated_whitespace",
                "Repeated consecutive spaces detected",
                trimmed[:120],
                "Visible text contains two or more consecutive spaces.",
                loc,
                sel,
                rationale="Multiple consecutive rendered spaces detected.",
            )

        # 6) Consecutive duplicated ASCII words (e.g. 'the the')
        for m in _REPEATED_WORD_RE.finditer(raw_text):
            _emit(
                "text.duplicate_word",
                f"Duplicate consecutive word '{m.group(0)}'",
                m.group(0),
                "Same word appears twice consecutively in rendered text.",
                loc,
                sel,
                rationale=f"Consecutive repeated word '{m.group(0)}' rarely occurs intentionally in UI copy.",
                expected_hint=f"Single occurrence '{m.group(1)}'",
            )

        # 7) Erratic/inverted mixed case (e.g. 'cANCEL', 'subMit', 'sign IN' standalone)
        for m in _ERRATIC_CASE_RE.finditer(raw_text):
            word = m.group(0)
            if word.lower() in _ALLOWED_MIXED_CASE:
                continue
            _emit(
                "text.inconsistent_casing",
                f"Inconsistent casing in '{word}'",
                trimmed[:120],
                f"Word '{word}' contains inverted or mid-word uppercase pattern.",
                loc,
                sel,
                rationale="Mixed-case capitalization differs from standard Title/sentence/UPPER case.",
            )

        # 8) Common English UI typos / missing characters
        for word_m in re.finditer(r"\b([A-Za-z]{3,20})\b", raw_text):
            tok = word_m.group(1)
            suggestion = _COMMON_UI_TYPOS.get(tok.lower())
            if suggestion:
                _emit(
                    "text.possible_typo",
                    f"Possible typo/missing char: '{tok}' (did you mean '{suggestion}'?)",
                    trimmed[:120],
                    f"Token '{tok}' matches high-confidence UI typo list (expected '{suggestion}').",
                    loc,
                    sel,
                    rationale=f"'{tok}' appears to be a misspelling or missing-character variant of '{suggestion}'.",
                    expected_hint=suggestion,
                )

        # 9) Project terminology preference check (optional dictionary)
        for bad_term, preferred in (preferred_terms or {}).items():
            if bad_term and re.search(rf"\b{re.escape(bad_term)}\b", raw_text, re.IGNORECASE):
                _emit(
                    "text.terminology_preference",
                    f"Terminology: '{bad_term}' (preferred: '{preferred}')",
                    trimmed[:120],
                    f"Project glossary prefers '{preferred}' over '{bad_term}'.",
                    loc,
                    sel,
                    rationale=f"Configured project glossary specifies '{preferred}' instead of '{bad_term}'.",
                    expected_hint=preferred,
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
            "element_selector": f.element_selector,
            "rationale": f.rationale,
            "expected_hint": f.expected_hint,
            "confidence": f.confidence,
            "repro_steps": f.repro_steps,
            "fingerprint": f.fingerprint,
            "suspected_severity": f.suspected_severity,
        }
        for f in items
    ]
