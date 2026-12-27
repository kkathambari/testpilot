"""Domain enums, state machines, and safe application error hierarchy."""

from __future__ import annotations

from enum import StrEnum


class EnvironmentKind(StrEnum):
    LOCAL = "local"
    DEV = "dev"
    QA = "qa"
    STAGING = "staging"
    PRODUCTION = "production"
    UNKNOWN = "unknown"


class ExtractionStatus(StrEnum):
    PENDING = "pending"
    EXTRACTED = "extracted"
    FAILED = "failed"


class CaseType(StrEnum):
    POSITIVE = "positive"
    NEGATIVE = "negative"
    EQUIVALENCE = "equivalence"
    BOUNDARY = "boundary"
    VALIDATION = "validation"
    UI = "ui"
    ACCESSIBILITY = "accessibility"
    SMOKE = "smoke"
    REGRESSION = "regression"


class CaseLifecycle(StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"
    ARCHIVED = "archived"


class ReviewStatus(StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"
    DISCARDED = "discarded"
    RETIRED = "retired"


class Priority(StrEnum):
    P0 = "P0"
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"


class Severity(StrEnum):
    CRITICAL = "Critical"
    HIGH = "High"
    MEDIUM = "Medium"
    LOW = "Low"


class BugStatus(StrEnum):
    DRAFT = "Draft"
    OPEN = "Open"
    IN_PROGRESS = "In Progress"
    FIXED = "Fixed"
    RETEST = "Retest"
    VERIFIED = "Verified"
    CLOSED = "Closed"
    REOPENED = "Reopened"
    DEFERRED = "Deferred"
    REJECTED = "Rejected"
    DUPLICATE = "Duplicate"


class Reproducibility(StrEnum):
    ALWAYS = "Always"
    SOMETIMES = "Sometimes"
    RARE = "Rare"
    UNKNOWN = "Unknown"


class RunMode(StrEnum):
    MANUAL = "manual"
    WEB = "web"
    API = "api"
    ANDROID = "android"
    MIXED = "mixed"


class RunState(StrEnum):
    DRAFT = "draft"
    RUNNING = "running"
    COMPLETED = "completed"
    CANCELED = "canceled"


class RunOutcome(StrEnum):
    NOT_RUN = "not_run"
    PASS = "pass"  # noqa: S105
    FAIL = "fail"
    BLOCKED = "blocked"
    SKIPPED = "skipped"


class JobKind(StrEnum):
    ANALYZE = "analyze"
    GENERATE_CASES = "generate_cases"
    DRAFT_BUG = "draft_bug"
    MENTOR_ANSWER = "mentor_answer"
    IMPORT = "import"
    EXPORT = "export"
    AUTOMATION_RUN = "automation_run"
    EXPLORATION_SCAN = "exploration_scan"
    SCREENSHOT_DIFF = "screenshot_diff"
    REPORT = "report"


class JobState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELED = "canceled"
    INTERRUPTED = "interrupted"


class AutomationPlanState(StrEnum):
    DRAFT = "draft"
    VALIDATED = "validated"
    APPROVED = "approved"
    QUEUED = "queued"
    RUNNING = "running"
    EXECUTED = "executed"
    CANCELED = "canceled"
    EXPIRED = "expired"


# Lifecycle transition tables (Section 7.1)
ALLOWED_BUG_TRANSITIONS: dict[BugStatus, set[BugStatus]] = {
    BugStatus.DRAFT: {BugStatus.OPEN, BugStatus.REJECTED, BugStatus.DUPLICATE},
    BugStatus.OPEN: {
        BugStatus.IN_PROGRESS,
        BugStatus.DEFERRED,
        BugStatus.REJECTED,
        BugStatus.DUPLICATE,
        BugStatus.FIXED,
    },
    BugStatus.IN_PROGRESS: {
        BugStatus.FIXED,
        BugStatus.DEFERRED,
        BugStatus.REJECTED,
        BugStatus.DUPLICATE,
    },
    BugStatus.FIXED: {BugStatus.RETEST, BugStatus.REOPENED},
    BugStatus.RETEST: {BugStatus.VERIFIED, BugStatus.REOPENED},
    BugStatus.VERIFIED: {BugStatus.CLOSED, BugStatus.REOPENED},
    BugStatus.CLOSED: {BugStatus.REOPENED},
    BugStatus.REOPENED: {BugStatus.IN_PROGRESS, BugStatus.FIXED, BugStatus.DEFERRED},
    BugStatus.DEFERRED: {BugStatus.OPEN, BugStatus.IN_PROGRESS, BugStatus.REJECTED},
    BugStatus.REJECTED: {BugStatus.OPEN},
    BugStatus.DUPLICATE: {BugStatus.OPEN},
}

ALLOWED_RUN_TRANSITIONS: dict[RunState, set[RunState]] = {
    RunState.DRAFT: {RunState.RUNNING, RunState.CANCELED},
    RunState.RUNNING: {RunState.COMPLETED, RunState.CANCELED},
    RunState.COMPLETED: set(),
    RunState.CANCELED: set(),
}


class AppError(Exception):
    """Base error with safe message & HTTP status mapping (no raw traces exposed)."""

    status_code: int = 400
    code: str = "bad_request"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status_code: int | None = None,
        field_errors: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code
        self.field_errors = field_errors


class NotFoundError(AppError):
    status_code = 404
    code = "not_found"


class ConflictError(AppError):
    status_code = 409
    code = "conflict"


class ValidationError(AppError):
    status_code = 422
    code = "validation_error"


class PayloadTooLargeError(AppError):
    status_code = 413
    code = "payload_too_large"


class UnauthorizedError(AppError):
    status_code = 401
    code = "unauthorized"


class PolicyDeniedError(AppError):
    status_code = 400
    code = "policy_denied"


class CapabilityUnavailableError(AppError):
    status_code = 503
    code = "capability_unavailable"


class TooManyJobsError(AppError):
    status_code = 429
    code = "job_capacity_exceeded"
