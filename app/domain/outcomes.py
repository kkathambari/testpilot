"""Standardized execution outcome taxonomy & semantics (Phase 2.4).

Guarantees uniform classification across browser, API, workflow, agent, and manual runs:
- Infrastructure failures (ERROR / BLOCKED) are NEVER treated as product defects.
- Missing assertions/evidence (OBSERVED / INCONCLUSIVE) are NEVER treated as PASS.
- AI suggestions are draft candidates, never confirmed defects.
"""

from __future__ import annotations

from enum import StrEnum


class StandardizedOutcome(StrEnum):
    PASS = "PASS"  # noqa: S105
    FAIL = "FAIL"
    BLOCKED = "BLOCKED"
    ERROR = "ERROR"
    SKIPPED = "SKIPPED"
    INCONCLUSIVE = "INCONCLUSIVE"
    OBSERVED = "OBSERVED"
    CANCELLED = "CANCELLED"


_ALIASES: dict[str, StandardizedOutcome] = {
    "pass": StandardizedOutcome.PASS,
    "passed": StandardizedOutcome.PASS,
    "succeeded": StandardizedOutcome.PASS,
    "fail": StandardizedOutcome.FAIL,
    "failed": StandardizedOutcome.FAIL,
    "blocked": StandardizedOutcome.BLOCKED,
    "error": StandardizedOutcome.ERROR,
    "internal_error": StandardizedOutcome.ERROR,
    "timeout": StandardizedOutcome.BLOCKED,
    "skipped": StandardizedOutcome.SKIPPED,
    "not_run": StandardizedOutcome.SKIPPED,
    "inconclusive": StandardizedOutcome.INCONCLUSIVE,
    "needs_clarification": StandardizedOutcome.INCONCLUSIVE,
    "observed": StandardizedOutcome.OBSERVED,
    "candidate": StandardizedOutcome.OBSERVED,
    "canceled": StandardizedOutcome.CANCELLED,
    "cancelled": StandardizedOutcome.CANCELLED,
    "interrupted": StandardizedOutcome.ERROR,
}

OUTCOME_DESCRIPTIONS: dict[StandardizedOutcome, str] = {
    StandardizedOutcome.PASS: "Explicit assertion(s) executed with evidence and matched expected behavior.",
    StandardizedOutcome.FAIL: "Explicit assertion(s) executed with evidence and contradicted expected behavior.",
    StandardizedOutcome.BLOCKED: "Precondition, scope policy, approval, or missing locator prevented execution.",
    StandardizedOutcome.ERROR: "Runner, network, timeout, or infrastructure failure (not a product defect).",
    StandardizedOutcome.SKIPPED: "Intentionally not executed in this run.",
    StandardizedOutcome.INCONCLUSIVE: "Execution completed but expected result is ambiguous or incomplete.",
    StandardizedOutcome.OBSERVED: "Evidence captured with no explicit pass/fail assertion.",
    StandardizedOutcome.CANCELLED: "Execution stopped explicitly by the operator before completion.",
}


def normalize_outcome(raw: str | None) -> StandardizedOutcome:
    """Map legacy or runner-specific outcome strings to StandardizedOutcome."""
    key = (raw or "").strip().lower()
    if key in _ALIASES:
        return _ALIASES[key]
    return StandardizedOutcome.INCONCLUSIVE


def is_product_defect_outcome(outcome: StandardizedOutcome | str) -> bool:
    """Return True ONLY for FAIL — infra/scope/cancelled/observed outcomes are never defects."""
    norm = outcome if isinstance(outcome, StandardizedOutcome) else normalize_outcome(outcome)
    return norm == StandardizedOutcome.FAIL


def is_successful_outcome(outcome: StandardizedOutcome | str) -> bool:
    """Return True ONLY for PASS — missing evidence or observed results never count as PASS."""
    norm = outcome if isinstance(outcome, StandardizedOutcome) else normalize_outcome(outcome)
    return norm == StandardizedOutcome.PASS


def classify_error_category(error_category: str | None) -> StandardizedOutcome:
    """Classify runner/policy error categories without mislabeling infra failures as FAIL."""
    cat = (error_category or "").strip().lower()
    if cat == "assertion":
        return StandardizedOutcome.FAIL
    if cat in {"scope", "policy", "mutation_denied", "missing_secret", "locator", "method_denied"}:
        return StandardizedOutcome.BLOCKED
    if cat in {"timeout", "network_error", "runner", "response_too_large", "internal_job_error"}:
        return StandardizedOutcome.ERROR
    if cat == "canceled":
        return StandardizedOutcome.CANCELLED
    return StandardizedOutcome.INCONCLUSIVE
