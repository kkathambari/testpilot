"""Strict Pydantic v2 schemas for structured AI outputs (Phase 1B — no silent defaults)."""

from __future__ import annotations

from pydantic import BaseModel, Field, model_validator

from app.domain.enums import CaseType, Priority, Reproducibility, Severity


class ExtractedRequirementItem(BaseModel):
    title: str = Field(min_length=3, max_length=255)
    content: str = Field(min_length=5, max_length=4000)
    source_locator: str = Field(default="", max_length=255)
    source_excerpt: str = Field(default="", max_length=1000)
    assumptions: list[str] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)


class AnalysisOutput(BaseModel):
    requirements: list[ExtractedRequirementItem] = Field(default_factory=list)
    workflows: list[str] = Field(default_factory=list)
    roles: list[str] = Field(default_factory=list)
    preconditions: list[str] = Field(default_factory=list)
    business_rules: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    missing_questions: list[str] = Field(default_factory=list)
    risk_areas: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    cited_source_ids: list[str] = Field(default_factory=list)


class TestStepDraft(BaseModel):
    action: str = Field(min_length=2, max_length=1000)
    data_ref: str | None = Field(default=None, max_length=255)
    expected: str = Field(min_length=2, max_length=1000)


class GeneratedCaseDraft(BaseModel):
    """Strict requirement-grounded test case draft schema (Phase 1B).

    Mandatory fields have NO silent defaults so small models cannot silently omit
    type, priority, requirement traceability, assumptions, or unanswered questions.
    Exploratory cases must set is_exploratory=True and are labeled separately.
    """

    title: str = Field(min_length=3, max_length=255)
    requirement_refs: list[str]
    requirement_revision: int | None = None
    is_exploratory: bool = False
    test_objective: str = Field(min_length=5, max_length=500)
    test_technique: str = Field(min_length=2, max_length=100)
    type: CaseType
    priority: Priority
    preconditions: list[str]
    input_data: list[str]
    steps: list[TestStepDraft] = Field(min_length=1, max_length=30)
    expected_summary: str = Field(min_length=3, max_length=1000)
    confirmed_facts: list[str]
    assumptions: list[str]
    unanswered_questions: list[str]

    @model_validator(mode="after")
    def validate_traceability_or_exploratory(self) -> GeneratedCaseDraft:
        cleaned_refs = [r.strip() for r in self.requirement_refs if r.strip()]
        if not self.is_exploratory and not cleaned_refs:
            raise ValueError(
                "requirement_refs must contain at least one valid requirement ID "
                "for non-exploratory test cases."
            )
        return self


class TestCaseGenerationOutput(BaseModel):
    cases: list[GeneratedCaseDraft] = Field(min_length=1, max_length=10)
    coverage_notes: list[str] = Field(default_factory=list)


class BugDraftOutput(BaseModel):
    title: str = Field(min_length=5, max_length=255)
    description: str = Field(default="", max_length=3000)
    preconditions: str = Field(default="", max_length=2000)
    steps: list[str] = Field(default_factory=list)
    expected: str = Field(default="", max_length=2000)
    actual: str = Field(default="Unknown (not provided by tester)", max_length=2000)
    severity: Severity = Severity.MEDIUM
    severity_rationale: str = Field(min_length=5, max_length=1000)
    priority: Priority = Priority.P2
    priority_rationale: str = Field(min_length=5, max_length=1000)
    reproducibility: Reproducibility = Reproducibility.UNKNOWN
    missing_fields: list[str] = Field(default_factory=list)
    suspected_cause_hypothesis: str = Field(default="", max_length=1000)


class MentorAnswerOutput(BaseModel):
    answer: str = Field(min_length=3, max_length=4000)
    referenced_ids: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    suggested_next_steps: list[str] = Field(default_factory=list)


class ConsistencyCheckOutput(BaseModel):
    """Optional LLM second-pass consistency validator output (e.g. Qwen3 4B)."""

    status: str = Field(pattern="^(OK|NEEDS_REQUIREMENT_CLARIFICATION|BLOCKED)$")
    issues: list[str] = Field(default_factory=list)
    rationale: str = Field(min_length=5, max_length=1000)
