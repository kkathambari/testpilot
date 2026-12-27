"""API request/response Pydantic DTOs (SRS Section 8)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from app.domain.enums import CaseType, EnvironmentKind, Priority, Reproducibility, Severity


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    key: str = Field(min_length=2, max_length=32)
    description: str = Field(default="", max_length=2000)
    timezone: str = Field(default="Asia/Kolkata", max_length=64)
    data_policy_note: str = Field(default="", max_length=1000)
    scope_acknowledged: bool = False


class ProjectUpdate(BaseModel):
    expected_version: int = Field(ge=1)
    name: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    timezone: str | None = Field(default=None, max_length=64)
    data_policy_note: str | None = Field(default=None, max_length=1000)
    scope_acknowledged: bool | None = None
    archived: bool | None = None


class ModuleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    parent_id: str | None = None


class ModuleUpdate(BaseModel):
    expected_version: int = Field(ge=1)
    name: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    parent_id: str | None = None
    archived: bool | None = None


class EnvironmentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    kind: EnvironmentKind = EnvironmentKind.LOCAL
    base_url: str = Field(default="", max_length=500)
    allowed_origins: list[str] = Field(default_factory=list)
    allowed_paths: list[str] = Field(default_factory=list)
    allow_mutations: bool = False
    authorization_note: str = Field(default="", max_length=1000)


class BuildCreate(BaseModel):
    environment_id: str
    label: str = Field(min_length=1, max_length=120)
    change_notes: str = Field(default="", max_length=2000)


class PastedSourceCreate(BaseModel):
    filename: str = Field(default="pasted_requirement.md", max_length=180)
    text: str = Field(min_length=1, max_length=200_000)
    source_group_id: str | None = None


class RequirementCreate(BaseModel):
    title: str = Field(min_length=2, max_length=255)
    content: str = Field(min_length=2, max_length=20_000)
    module_id: str | None = None
    source_document_id: str | None = None
    source_locator: str = Field(default="", max_length=255)
    assumptions: list[str] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)
    roles: list[str] = Field(default_factory=list)
    preconditions: list[str] = Field(default_factory=list)
    business_rules: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    risk_areas: list[str] = Field(default_factory=list)
    approve: bool = False


class RequirementUpdate(BaseModel):
    expected_version: int = Field(ge=1)
    title: str | None = Field(default=None, max_length=255)
    content: str | None = Field(default=None, max_length=20_000)
    module_id: str | None = None
    source_locator: str | None = None
    assumptions: list[str] | None = None
    questions: list[str] | None = None
    roles: list[str] | None = None
    preconditions: list[str] | None = None
    business_rules: list[str] | None = None
    dependencies: list[str] | None = None
    risk_areas: list[str] | None = None
    approve: bool = False
    archived: bool | None = None


class StepInput(BaseModel):
    action: str = Field(min_length=1, max_length=1000)
    data_ref: str | None = Field(default=None, max_length=255)
    expected: str = Field(min_length=1, max_length=1000)


class CaseCreate(BaseModel):
    title: str = Field(min_length=3, max_length=255)
    case_type: CaseType = CaseType.POSITIVE
    priority: Priority = Priority.P2
    preconditions: list[str] = Field(default_factory=list)
    steps: list[StepInput] = Field(min_length=1)
    test_data: dict[str, Any] = Field(default_factory=dict)
    expected_summary: str = Field(default="", max_length=1000)
    module_id: str | None = None
    tags: list[str] = Field(default_factory=list)
    requirement_revision_ids: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)
    as_draft: bool = True
    confirm_duplicate: bool = False


class CaseUpdate(BaseModel):
    expected_version: int = Field(ge=1)
    title: str | None = Field(default=None, max_length=255)
    case_type: CaseType | None = None
    priority: Priority | None = None
    preconditions: list[str] | None = None
    steps: list[StepInput] | None = None
    test_data: dict[str, Any] | None = None
    expected_summary: str | None = None
    module_id: str | None = None
    tags: list[str] | None = None
    requirement_revision_ids: list[str] | None = None
    assumptions: list[str] | None = None
    questions: list[str] | None = None


class CaseApprovalRequest(BaseModel):
    expected_version: int = Field(ge=1)
    confirm_duplicate: bool = False


class CaseBulkActionRequest(BaseModel):
    action: str = Field(pattern="^(approve|discard)$")
    items: list[dict[str, Any]] = Field(min_length=1, max_length=100)
    confirm_duplicate: bool = False


class BugCreate(BaseModel):
    title: str = Field(min_length=3, max_length=255)
    description: str = Field(default="", max_length=3000)
    preconditions: str = Field(default="", max_length=2000)
    steps: list[str] = Field(default_factory=list)
    expected: str = Field(default="", max_length=2000)
    actual: str = Field(default="", max_length=2000)
    environment_label: str = Field(default="", max_length=120)
    build_label: str = Field(default="", max_length=120)
    severity: Severity = Severity.MEDIUM
    severity_rationale: str = Field(default="", max_length=1000)
    priority: Priority = Priority.P2
    priority_rationale: str = Field(default="", max_length=1000)
    reproducibility: Reproducibility = Reproducibility.UNKNOWN
    suspected_cause: str = Field(default="", max_length=1000)
    module_id: str | None = None
    related_case_id: str | None = None


class BugUpdate(BaseModel):
    expected_version: int = Field(ge=1)
    title: str | None = Field(default=None, max_length=255)
    description: str | None = None
    preconditions: str | None = None
    steps: list[str] | None = None
    expected: str | None = None
    actual: str | None = None
    environment_label: str | None = None
    build_label: str | None = None
    severity: Severity | None = None
    severity_rationale: str | None = None
    priority: Priority | None = None
    priority_rationale: str | None = None
    reproducibility: Reproducibility | None = None
    suspected_cause: str | None = None
    retest_note: str | None = None
    module_id: str | None = None


class BugTransitionRequest(BaseModel):
    expected_version: int = Field(ge=1)
    to_status: str
    note: str = Field(default="", max_length=1000)


class AnalyzeRequest(BaseModel):
    source_ids: list[str] = Field(default_factory=list)
    revision_ids: list[str] = Field(default_factory=list)
    focus: str = Field(default="", max_length=500)
    max_items: int = Field(default=10, ge=1, le=25)
    model: str | None = None


class GenerateCasesRequest(BaseModel):
    requirement_revision_ids: list[str] = Field(min_length=1)
    types: list[CaseType] = Field(default_factory=lambda: [CaseType.POSITIVE, CaseType.NEGATIVE])
    max_cases: int = Field(default=5, ge=1, le=10)
    instructions: str = Field(default="", max_length=1000)
    model: str | None = None


class DraftBugAIRequest(BaseModel):
    notes: str = Field(default="", max_length=4000)
    expected: str = Field(default="", max_length=2000)
    actual: str = Field(default="", max_length=2000)
    environment_label: str = Field(default="", max_length=120)
    build_label: str = Field(default="", max_length=120)
    case_id: str | None = None
    model: str | None = None


class ChatSessionCreate(BaseModel):
    title: str = Field(default="Testing Mentor Chat", max_length=200)


class ChatMessageCreate(BaseModel):
    question: str = Field(min_length=2, max_length=4000)
    model: str | None = None


class ExportRequest(BaseModel):
    export_type: str = Field(pattern="^(cases|bugs)$")
    format: str = Field(pattern="^(csv|xlsx)$")
    scope: str = Field(default="all", max_length=32)
    item_ids: list[str] | None = None


class SettingsUpdate(BaseModel):
    ollama_model: str | None = Field(default=None, max_length=128)
    ai_case_batch: int | None = Field(default=None, ge=1, le=10)
    app_timezone: str | None = Field(default=None, max_length=64)
