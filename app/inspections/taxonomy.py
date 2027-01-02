"""Unified defect taxonomy separating severity from confidence (Phase 4.1)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class DefectCategory(StrEnum):
    FUNCTIONAL_DEFECT = "functional_defect"
    WORKFLOW_INCONSISTENCY = "workflow_inconsistency"
    RESPONSIVE_DEFECT = "responsive_defect"
    VISUAL_DEFECT = "visual_defect"
    TEXT_DEFECT = "text_defect"
    INPUT_VALIDATION_DEFECT = "input_validation_defect"
    ACCESSIBILITY_FINDING = "accessibility_finding"
    API_DEFECT = "api_defect"
    INFRASTRUCTURE_FAILURE = "infrastructure_failure"


class FindingSeverity(StrEnum):
    CRITICAL = "Critical"
    HIGH = "High"
    MEDIUM = "Medium"
    LOW = "Low"


class FindingConfidence(StrEnum):
    CONFIRMED = "confirmed"
    ASSERTED = "asserted"
    OBSERVED = "observed"
    CANDIDATE = "candidate"
    NEEDS_CLARIFICATION = "needs_clarification"


@dataclass(frozen=True)
class StandardizedFindingRecord:
    finding_id: str
    title: str
    category: DefectCategory
    severity: FindingSeverity
    confidence: FindingConfidence
    evidence_ref: str
    expected_behavior: str | None
    actual_behavior: str
    repro_steps: list[str]
    environment: str
    timestamp_iso: str
    source_rule: str
    verification_status: str = "NEW"
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "finding_id": self.finding_id,
            "title": self.title,
            "category": self.category.value,
            "severity": self.severity.value,
            "confidence": self.confidence.value,
            "evidence_ref": self.evidence_ref,
            "expected_behavior": self.expected_behavior,
            "actual_behavior": self.actual_behavior,
            "repro_steps": list(self.repro_steps),
            "environment": self.environment,
            "timestamp_iso": self.timestamp_iso,
            "source_rule": self.source_rule,
            "verification_status": self.verification_status,
            "metadata": dict(self.metadata),
        }


def classify_rule_to_category(rule_id: str) -> DefectCategory:
    """Map stable rule/check IDs to the canonical Phase 4 defect taxonomy."""
    rid = (rule_id or "").strip().lower()
    if rid.startswith("text."):
        return DefectCategory.TEXT_DEFECT
    if rid.startswith("a11y."):
        return DefectCategory.ACCESSIBILITY_FINDING
    if rid.startswith("visual."):
        return DefectCategory.VISUAL_DEFECT
    if rid.startswith(
        ("layout.horizontal_overflow", "layout.control_off_viewport", "layout.responsive")
    ):
        return DefectCategory.RESPONSIVE_DEFECT
    if rid.startswith("layout."):
        return DefectCategory.VISUAL_DEFECT
    if rid.startswith(("input.", "field.")):
        return DefectCategory.INPUT_VALIDATION_DEFECT
    if rid.startswith("api."):
        return DefectCategory.API_DEFECT
    if rid.startswith(("workflow.", "nav.")):
        return DefectCategory.WORKFLOW_INCONSISTENCY
    if rid.startswith(("runner.", "infra.", "network.", "timeout", "scope.", "policy.")):
        return DefectCategory.INFRASTRUCTURE_FAILURE
    return DefectCategory.FUNCTIONAL_DEFECT


def normalize_confidence(raw: str | None) -> FindingConfidence:
    key = (raw or "").strip().lower()
    for c in FindingConfidence:
        if c.value == key:
            return c
    return FindingConfidence.CANDIDATE


def normalize_severity(raw: str | None) -> FindingSeverity:
    key = (raw or "").strip().lower()
    for s in FindingSeverity:
        if s.value.lower() == key:
            return s
    return FindingSeverity.MEDIUM
