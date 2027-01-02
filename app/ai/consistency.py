"""Post-generation requirement-consistency & contradiction detection (Phase 1B Task 3).

Never auto-discards uncertain cases. Flags findings as:
- OK
- NEEDS_REQUIREMENT_CLARIFICATION (missing/ambiguous rule or invented navigation/message)
- BLOCKED (direct contradiction against a confirmed requirement)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

_PW_RANGE_RE = re.compile(r"password[^.;\n]{0,40}?(\d+)\s*(?:-|to)\s*(\d+)\s*char", re.IGNORECASE)
_CAP_PCT_RE = re.compile(
    r"(?:capped\s+at|max(?:imum)?\s+(?:promo\s+)?discount[^.\n]{0,20})\s*(\d+)\s*%", re.IGNORECASE
)
_EXPIRY_MIN_RE = re.compile(r"expir\w*[^.;\n]{0,25}?(\d+)\s*min", re.IGNORECASE)
_CHAR_LEN_RE = re.compile(r"\b(\d+)\s*(?:-|\s)?char", re.IGNORECASE)
_MIN_WAIT_RE = re.compile(r"(?:wait|after)\s+(\d+)\s*min", re.IGNORECASE)
_PCT_VAL_RE = re.compile(r"\b(\d+)\s*%")


@dataclass(frozen=True)
class ConsistencyIssue:
    code: str
    severity: str  # "BLOCKED" | "NEEDS_REQUIREMENT_CLARIFICATION"
    requirement_id: str
    conflicting_requirement: str
    generated_expected: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {
            "code": self.code,
            "severity": self.severity,
            "requirement_id": self.requirement_id,
            "conflicting_requirement": self.conflicting_requirement,
            "generated_expected": self.generated_expected,
            "message": self.message,
        }


@dataclass
class ConsistencyReport:
    status: str = "OK"  # "OK" | "NEEDS_REQUIREMENT_CLARIFICATION" | "BLOCKED"
    issues: list[ConsistencyIssue] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "issue_count": len(self.issues),
            "issues": [i.to_dict() for i in self.issues],
        }


def _collect_case_text(case_dict: dict[str, Any]) -> tuple[str, str, str]:
    title = str(case_dict.get("title") or "")
    summary = str(case_dict.get("expected_summary") or "")
    step_actions = " ".join(str(s.get("action") or "") for s in (case_dict.get("steps") or []))
    step_expected = " ".join(str(s.get("expected") or "") for s in (case_dict.get("steps") or []))
    expected_all = f"{summary} {step_expected}".strip()
    actions_all = f"{title} {step_actions}".strip()
    return actions_all, expected_all, f"{actions_all} {expected_all}".strip()


def check_case_consistency(
    case_dict: dict[str, Any],
    *,
    requirement_id: str,
    requirement_text: str,
) -> ConsistencyReport:
    """Inspect a generated test case draft against its confirmed requirement text."""
    req_low = requirement_text.lower()
    actions_all, expected_all, full_text = _collect_case_text(case_dict)
    exp_low = expected_all.lower()
    act_low = actions_all.lower()
    issues: list[ConsistencyIssue] = []

    # 1) Account lockout hallucination when no lockout rule is specified
    lockout_unspecified = ("lockout" not in req_low and "locked out" not in req_low) or bool(
        re.search(
            r"lockout[^.\n]{0,45}\bnot\s+specified\b|\bunspecified\b[^.\n]{0,30}lockout", req_low
        )
    )
    if lockout_unspecified and re.search(
        r"\b(account\s+lockout|account\s+is\s+locked|locked\s+out|lock\s+the\s+account)\b", exp_low
    ):
        issues.append(
            ConsistencyIssue(
                code="hallucinated_lockout",
                severity="NEEDS_REQUIREMENT_CLARIFICATION",
                requirement_id=requirement_id,
                conflicting_requirement="No account lockout behavior/duration is confirmed in this requirement.",
                generated_expected=expected_all[:280],
                message="Expected result asserts account lockout even though lockout is unspecified.",
            )
        )

    # 2) Email-existence / account-existence disclosure when privacy requirement prohibits it
    privacy_non_disclosure = bool(
        re.search(
            r"(?:does\s+not|without|never|must\s+not|prohibit\w*)\s+(?:reveal|leak|disclose|expose|indicate)[^.\n]{0,50}(?:email|account|user)(?:\s+exist|\s+status|\s+registration)?",
            req_low,
        )
    )
    if privacy_non_disclosure:
        disclosure_patterns = (
            r"\b(email\s+(?:address\s+)?does\s+not\s+exist|account\s+(?:does\s+not\s+exist|not\s+found)|"
            r"not\s+registered|user\s+is\s+informed[^.\n]{0,35}does\s+not\s+exist|"
            r"inform[^.\n]{0,25}email\s+does\s+not\s+exist)\b",
            r"\b(?:identif(?:y|ies)|detects?|distinguish(?:es)?|differentiates?|indicates?|shows?|displays?|reveals?|reports?)\s+(?:a|an|the)?\s*non[- ]?exist(?:ent|ing)\s+(?:email|account|user)\b",
            r"\b(?:handles?|checks?|verifies?)\b[^.\n]{0,50}\bemail\s+(?:either\s+)?exists?\s+or\s+does\s+not\s+exist\b",
            r"\b(?:tells?|shows?|displays?|reveals?|indicates?)\s+whether\s+(?:the\s+)?(?:email|account|user)\s+(?:exists?|is\s+registered)\b",
        )
        negated_ok = bool(
            re.search(
                r"\b(?:without|never|does\s+not|must\s+not|not)\s+(?:reveal|leak|disclose|indicate|identify|distinguish|show|tell)[^.\n]{0,35}(?:email|account|exist)",
                exp_low,
            )
        )
        if not negated_ok and any(re.search(pat, exp_low) for pat in disclosure_patterns):
            issues.append(
                ConsistencyIssue(
                    code="privacy_email_disclosure",
                    severity="BLOCKED",
                    requirement_id=requirement_id,
                    conflicting_requirement="Requirement prohibits revealing/leaking whether the email or account exists.",
                    generated_expected=expected_all[:280],
                    message="Direct contradiction: expected result discloses or differentiates email/account existence.",
                )
            )

    # 2b) Authorization violation: unauthorized/unauthenticated action classified as success
    authz_required = bool(
        re.search(
            r"\b(unauthorized|unauthenticated|forbidden|must\s+be\s+(?:authenticated|logged\s+in|authorized)|only\s+authorized|role\s+required|access\s+denied)\b",
            req_low,
        )
    )
    if authz_required and re.search(
        r"\b(unauthorized|unauthenticated|without\s+(?:permission|auth|login|token|role))\b",
        act_low,
    ):
        if re.search(
            r"\b(succeeds?|granted|allowed|accepted|returns?\s+200|created\s+successfully|access\s+provided)\b",
            exp_low,
        ) and not re.search(
            r"\b(reject|deny|denied|forbidden|401|403|error|blocked|prevent|redirect\s+to\s+login|not\s+allowed|not\s+authorized)\b",
            exp_low,
        ):
            issues.append(
                ConsistencyIssue(
                    code="authorization_violation",
                    severity="BLOCKED",
                    requirement_id=requirement_id,
                    conflicting_requirement="Requirement restricts access to authorized/authenticated users.",
                    generated_expected=expected_all[:280],
                    message="Direct contradiction: unauthorized/unauthenticated action is expected to succeed.",
                )
            )

    # 3) Incorrect password validation boundaries (only when match refers to password, not username/note/title)
    pw_match = _PW_RANGE_RE.search(requirement_text)
    if pw_match:
        pw_min, pw_max = int(pw_match.group(1)), int(pw_match.group(2))
        other_field_re = re.compile(
            r"\b(username|user\s+name|title|name|note|comment|email|bio|slug|code)\b", re.IGNORECASE
        )
        for len_match in _CHAR_LEN_RE.finditer(full_text):
            ctx_before = full_text[max(0, len_match.start() - 32) : len_match.start()].lower()
            if other_field_re.search(ctx_before) and "password" not in ctx_before:
                continue
            val = int(len_match.group(1))
            if val < pw_min or val > pw_max:
                # Out-of-range length expecting success is a contradiction
                if re.search(
                    r"\b(successfully\s+log|login\s+succeeds|registered\s+successfully|accepted)\b",
                    exp_low,
                ) and not re.search(r"\b(error|reject|fail|invalid|denied)\b", exp_low):
                    issues.append(
                        ConsistencyIssue(
                            code="password_boundary_contradiction",
                            severity="BLOCKED",
                            requirement_id=requirement_id,
                            conflicting_requirement=f"Confirmed password length range is {pw_min}-{pw_max} chars.",
                            generated_expected=expected_all[:280],
                            message=f"Out-of-range password length ({val}) appears expected to succeed.",
                        )
                    )
                    break
            # Mislabeling >pw_max (e.g. 65) as "maximum length"
            if val == pw_max + 1 and re.search(
                rf"{val}\s*characters?[^.\n]{{0,25}}maximum\s+length", full_text.lower()
            ):
                issues.append(
                    ConsistencyIssue(
                        code="password_boundary_mislabel",
                        severity="NEEDS_REQUIREMENT_CLARIFICATION",
                        requirement_id=requirement_id,
                        conflicting_requirement=f"Confirmed maximum password length is {pw_max}, not {val}.",
                        generated_expected=expected_all[:280],
                        message=f"Test labels {val} characters as 'maximum length' instead of above-maximum.",
                    )
                )

    # 4) Promo-code cap contradiction
    cap_match = _CAP_PCT_RE.search(requirement_text)
    if cap_match:
        cap = int(cap_match.group(1))
        pct_vals = [int(m.group(1)) for m in _PCT_VAL_RE.finditer(full_text)]
        if any(v > cap for v in pct_vals):
            if re.search(r"discount\s+applied\s+as\s+expected", exp_low) and re.search(
                r"\b(error|redirect|reject|exceeds)\b", exp_low
            ):
                issues.append(
                    ConsistencyIssue(
                        code="promo_self_contradiction",
                        severity="BLOCKED",
                        requirement_id=requirement_id,
                        conflicting_requirement=f"Promo discount is capped at {cap}%.",
                        generated_expected=expected_all[:280],
                        message="Self-contradictory promo expectation: says both 'applied as expected' and 'error/redirect'.",
                    )
                )
        # Wrong step ordering: clicking Checkout/Submit before entering promo code
        if re.search(r"click\s+(?:checkout|submit)\b.*enter\s+invalid\s+promo", act_low):
            issues.append(
                ConsistencyIssue(
                    code="promo_step_order",
                    severity="NEEDS_REQUIREMENT_CLARIFICATION",
                    requirement_id=requirement_id,
                    conflicting_requirement="Promo code must be entered before finalizing checkout.",
                    generated_expected=actions_all[:280],
                    message="Action sequence appears to click checkout/submit before entering the promo code.",
                )
            )

    # 5) Token-expiration & single-use contradiction
    exp_match = _EXPIRY_MIN_RE.search(requirement_text)
    if exp_match:
        limit_min = int(exp_match.group(1))
        waits = [int(m.group(1)) for m in _MIN_WAIT_RE.finditer(act_low)]
        if any(w > limit_min for w in waits) and re.search(
            r"\b(reset\s+succeeds|password\s+(?:is\s+)?changed|successfully\s+reset)\b", exp_low
        ):
            issues.append(
                ConsistencyIssue(
                    code="token_expiry_contradiction",
                    severity="BLOCKED",
                    requirement_id=requirement_id,
                    conflicting_requirement=f"Reset token expires after {limit_min} minutes.",
                    generated_expected=expected_all[:280],
                    message=f"Expired token (> {limit_min} min) appears expected to succeed.",
                )
            )
    if "single-use" in req_low and re.search(r"\breuse[sd]?\b|\bsecond\s+time\b", act_low):
        if re.search(
            r"\b(succeeds|password\s+changed\s+twice|accepted)\b", exp_low
        ) and not re.search(r"\b(reject|error|invalid|expired|fail)\b", exp_low):
            issues.append(
                ConsistencyIssue(
                    code="single_use_token_contradiction",
                    severity="BLOCKED",
                    requirement_id=requirement_id,
                    conflicting_requirement="Reset token is single-use.",
                    generated_expected=expected_all[:280],
                    message="Direct contradiction: reused single-use token is expected to succeed.",
                )
            )

    # 6) Invented navigation or specificity copied from another module
    if "redirect" not in req_low and re.search(
        r"redirected\s+back\s+to\s+the\s+login\s+page", exp_low
    ):
        issues.append(
            ConsistencyIssue(
                code="invented_navigation",
                severity="NEEDS_REQUIREMENT_CLARIFICATION",
                requirement_id=requirement_id,
                conflicting_requirement="Requirement does not specify redirect back to login page.",
                generated_expected=expected_all[:280],
                message="Expected result specifies a redirect target not confirmed in the requirement.",
            )
        )
    if "forgot password" in req_low or "reset link" in req_low:
        if "uniqueness" in exp_low and "unique" not in req_low:
            issues.append(
                ConsistencyIssue(
                    code="cross_module_hallucination",
                    severity="NEEDS_REQUIREMENT_CLARIFICATION",
                    requirement_id=requirement_id,
                    conflicting_requirement="Email uniqueness belongs to registration, not password reset.",
                    generated_expected=expected_all[:280],
                    message="Expected result asserts email uniqueness check not stated in reset requirement.",
                )
            )

    # 7) Explicit spec-gap text pasted as expected result
    if re.search(r"\bnot\s+specified\b", exp_low):
        issues.append(
            ConsistencyIssue(
                code="spec_gap_as_expected",
                severity="NEEDS_REQUIREMENT_CLARIFICATION",
                requirement_id=requirement_id,
                conflicting_requirement="Open specification gaps belong in unanswered_questions, not expected results.",
                generated_expected=expected_all[:280],
                message="Expected result states behavior is 'not specified' instead of moving it to unanswered_questions.",
            )
        )

    # 8) Cross-module phrase contamination (e.g. auth phrases leaking into search/checkout)
    if not re.search(r"\b(login|log\s+in|logged\s+in|sign\s+in|authentication)\b", req_low):
        if re.search(r"\buser\s+not\s+logged\s+in\b", exp_low):
            issues.append(
                ConsistencyIssue(
                    code="cross_module_bleed_login",
                    severity="NEEDS_REQUIREMENT_CLARIFICATION",
                    requirement_id=requirement_id,
                    conflicting_requirement="Selected requirement does not define login-state errors.",
                    generated_expected=expected_all[:280],
                    message="Expected result references 'user not logged in' not present in the selected requirement.",
                )
            )
    if not re.search(r"\b(reveal|leak|email\s+exist|without\s+revealing)\b", req_low):
        if re.search(r"\bwithout\s+revealing\s+(?:the\s+)?(?:email|keyword)\b", exp_low):
            issues.append(
                ConsistencyIssue(
                    code="cross_module_bleed_privacy",
                    severity="NEEDS_REQUIREMENT_CLARIFICATION",
                    requirement_id=requirement_id,
                    conflicting_requirement="Selected requirement does not define a non-disclosure rule for this field.",
                    generated_expected=expected_all[:280],
                    message="Expected result contains an unsupported non-disclosure phrase likely borrowed from another module.",
                )
            )

    # 9) Assertion specificity, test-type alignment, unsupported assumptions & feasibility
    issues.extend(check_assertion_specificity(case_dict, requirement_id=requirement_id))
    issues.extend(check_test_type_alignment(case_dict, requirement_id=requirement_id))
    issues.extend(
        check_unsupported_assumptions(
            case_dict, requirement_id=requirement_id, requirement_text=requirement_text
        )
    )
    issues.extend(check_execution_feasibility(case_dict, requirement_id=requirement_id))

    if any(i.severity == "BLOCKED" for i in issues):
        status = "BLOCKED"
    elif issues:
        status = "NEEDS_REQUIREMENT_CLARIFICATION"
    else:
        status = "OK"
    return ConsistencyReport(status=status, issues=issues)


_VAGUE_EXPECTED_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bsystem\s+works\s+correctly\b", re.IGNORECASE), "system works correctly"),
    (re.compile(r"\bvalidation\s+happens\b", re.IGNORECASE), "validation happens"),
    (
        re.compile(
            r"\b(?:proper|appropriate)\s+(?:response|message|error|handling)\b", re.IGNORECASE
        ),
        "proper/appropriate response",
    ),
    (
        re.compile(r"\b(?:data|input|error)\s+is\s+handled\s+securely\b", re.IGNORECASE),
        "handled securely",
    ),
    (re.compile(r"\bcorrectly\s+handles\b", re.IGNORECASE), "correctly handles"),
    (re.compile(r"\bbehaves?\s+as\s+expected\b", re.IGNORECASE), "behaves as expected"),
    (re.compile(r"\bworks?\s+as\s+expected\b", re.IGNORECASE), "works as expected"),
)


def check_assertion_specificity(
    case_dict: dict[str, Any], *, requirement_id: str
) -> list[ConsistencyIssue]:
    """Flag vague, non-measurable expected results that lack concrete verification criteria."""
    _, expected_all, _ = _collect_case_text(case_dict)
    issues: list[ConsistencyIssue] = []
    for pat, label in _VAGUE_EXPECTED_PATTERNS:
        if pat.search(expected_all):
            issues.append(
                ConsistencyIssue(
                    code="vague_assertion",
                    severity="NEEDS_REQUIREMENT_CLARIFICATION",
                    requirement_id=requirement_id,
                    conflicting_requirement="Expected results must describe observable, measurable outcomes.",
                    generated_expected=expected_all[:280],
                    message=f"Vague expected result phrase detected ('{label}'). Replace with concrete UI/state/API check.",
                )
            )
            break
    if len(expected_all.strip()) < 15:
        issues.append(
            ConsistencyIssue(
                code="underspecified_expected",
                severity="NEEDS_REQUIREMENT_CLARIFICATION",
                requirement_id=requirement_id,
                conflicting_requirement="Expected result is too brief to verify objectively.",
                generated_expected=expected_all[:280],
                message="Expected result is under 15 characters; add measurable observable criteria.",
            )
        )
    return issues


def check_test_type_alignment(
    case_dict: dict[str, Any], *, requirement_id: str
) -> list[ConsistencyIssue]:
    """Detect misleading test-type labels vs the case's stated title/objective."""
    declared = str(case_dict.get("type") or "").strip().lower()
    title_obj = f"{case_dict.get('title') or ''} {case_dict.get('test_objective') or ''}".lower()
    issues: list[ConsistencyIssue] = []

    if declared == "positive" and re.search(
        r"\b(negative|invalid|reject\w*|error|missing\s+required|unauthorized|expired|forbidden|empty\s+input|below\s+min|above\s+max)\b",
        title_obj,
    ):
        issues.append(
            ConsistencyIssue(
                code="misclassified_test_type",
                severity="NEEDS_REQUIREMENT_CLARIFICATION",
                requirement_id=requirement_id,
                conflicting_requirement="Test type must match the actual scenario polarity/objective.",
                generated_expected=f"type={declared} on '{title_obj[:100]}'",
                message="Negative/error scenario is misclassified as 'positive'.",
            )
        )
    elif declared == "validation" and re.search(
        r"\b(boundary|at\s+min|at\s+max|below\s+min|above\s+max|min\s*-\s*1|max\s*\+\s*1)\b",
        title_obj,
    ):
        issues.append(
            ConsistencyIssue(
                code="misclassified_boundary_type",
                severity="NEEDS_REQUIREMENT_CLARIFICATION",
                requirement_id=requirement_id,
                conflicting_requirement="Boundary-value scenarios should use type='boundary'.",
                generated_expected=f"type={declared} on '{title_obj[:100]}'",
                message="Boundary scenario is labeled 'validation' instead of 'boundary'.",
            )
        )
    elif declared in {"positive", "functional", "smoke"} and re.search(
        r"\b(aria|wcag|alt\s+text|screen\s+reader|keyboard\s+focus|missing\s+label|tab\s+order)\b",
        title_obj,
    ):
        issues.append(
            ConsistencyIssue(
                code="misclassified_accessibility_type",
                severity="NEEDS_REQUIREMENT_CLARIFICATION",
                requirement_id=requirement_id,
                conflicting_requirement="Accessibility scenarios should use type='accessibility'.",
                generated_expected=f"type={declared} on '{title_obj[:100]}'",
                message="Accessibility scenario is not labeled 'accessibility'.",
            )
        )
    elif declared in {"positive", "functional"} and re.search(
        r"\b(negative\s+scenario)\b", title_obj
    ):
        issues.append(
            ConsistencyIssue(
                code="misclassified_negative_type",
                severity="NEEDS_REQUIREMENT_CLARIFICATION",
                requirement_id=requirement_id,
                conflicting_requirement="Negative scenarios should use type='negative'.",
                generated_expected=f"type={declared} on '{title_obj[:100]}'",
                message="Explicit negative scenario should use type='negative'.",
            )
        )
    return issues


def check_unsupported_assumptions(
    case_dict: dict[str, Any], *, requirement_id: str, requirement_text: str
) -> list[ConsistencyIssue]:
    """Flag fabricated HTTP status codes absent from requirement text."""
    req_low = requirement_text.lower()
    _, expected_all, _ = _collect_case_text(case_dict)
    exp_low = expected_all.lower()
    issues: list[ConsistencyIssue] = []
    http_codes = re.findall(r"\bhttp\s*(?:status\s*)?([245]\d{2})\b", exp_low)
    for code in http_codes:
        if code not in req_low:
            issues.append(
                ConsistencyIssue(
                    code="unsupported_http_code",
                    severity="NEEDS_REQUIREMENT_CLARIFICATION",
                    requirement_id=requirement_id,
                    conflicting_requirement=f"Requirement does not specify HTTP {code}.",
                    generated_expected=expected_all[:280],
                    message=f"Expected result asserts HTTP {code} without explicit requirement support; confirm or move to unanswered_questions.",
                )
            )
            break
    return issues


def check_execution_feasibility(
    case_dict: dict[str, Any], *, requirement_id: str
) -> list[ConsistencyIssue]:
    """Verify explicitly supplied preconditions and steps are non-empty for execution."""
    issues: list[ConsistencyIssue] = []
    if "steps" in case_dict and not (case_dict.get("steps") or []):
        issues.append(
            ConsistencyIssue(
                code="missing_steps",
                severity="NEEDS_REQUIREMENT_CLARIFICATION",
                requirement_id=requirement_id,
                conflicting_requirement="Executable cases require at least one action/expected step.",
                generated_expected="",
                message="No executable steps present in test case.",
            )
        )
    if "preconditions" in case_dict and not (case_dict.get("preconditions") or []):
        issues.append(
            ConsistencyIssue(
                code="missing_preconditions",
                severity="NEEDS_REQUIREMENT_CLARIFICATION",
                requirement_id=requirement_id,
                conflicting_requirement="Executable cases should list starting preconditions.",
                generated_expected="",
                message="Preconditions list is empty; state required starting context.",
            )
        )
    return issues
