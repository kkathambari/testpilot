"""Defect report drafting, CRUD, lifecycle transitions, and duplicate suggestions (FR-106)."""

from __future__ import annotations

from difflib import SequenceMatcher
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Bug, BugEvent, Module, TestCase
from app.db.repositories import (
    get_project_or_404,
    get_scoped_or_404,
    next_display_id,
    record_audit_event,
)
from app.domain.enums import (
    ALLOWED_BUG_TRANSITIONS,
    BugStatus,
    ConflictError,
    Priority,
    Reproducibility,
    Severity,
    ValidationError,
)
from app.domain.time_utils import utc_now
from app.policy.redaction import redact_text


def compute_missing_bug_fields(
    *,
    actual: str,
    expected: str,
    steps: list[str],
    environment_label: str,
    build_label: str,
    reproducibility: str,
) -> list[str]:
    missing: list[str] = []
    norm_actual = actual.strip().lower()
    if not norm_actual or "unknown" in norm_actual and "not provided" in norm_actual:
        missing.append("actual")
    if not expected.strip():
        missing.append("expected")
    if not [s for s in steps if s.strip()]:
        missing.append("steps")
    if not environment_label.strip():
        missing.append("environment")
    if not build_label.strip():
        missing.append("build")
    if reproducibility == Reproducibility.UNKNOWN.value:
        missing.append("reproducibility")
    return missing


def find_similar_bugs(
    session: Session, project_id: str, title: str, *, exclude_bug_id: str | None = None
) -> list[dict[str, Any]]:
    norm = title.strip().lower()
    if not norm:
        return []
    bugs = (
        session.execute(select(Bug).where(Bug.project_id == project_id, Bug.archived_at.is_(None)))
        .scalars()
        .all()
    )
    matches: list[dict[str, Any]] = []
    for bug in bugs:
        if exclude_bug_id and bug.id == exclude_bug_id:
            continue
        score = SequenceMatcher(None, norm, bug.title.strip().lower()).ratio()
        if score >= 0.72:
            matches.append(
                {
                    "bug_id": bug.id,
                    "display_id": bug.display_id,
                    "title": bug.title,
                    "status": bug.status,
                    "similarity": round(score, 2),
                }
            )
    matches.sort(key=lambda x: float(x["similarity"]), reverse=True)
    return matches[:5]


def create_bug(
    session: Session,
    project_id: str,
    *,
    title: str,
    description: str = "",
    preconditions: str = "",
    steps: list[str] | None = None,
    expected: str = "",
    actual: str = "",
    environment_label: str = "",
    build_label: str = "",
    severity: str = Severity.MEDIUM.value,
    severity_rationale: str = "",
    priority: str = Priority.P2.value,
    priority_rationale: str = "",
    reproducibility: str = Reproducibility.UNKNOWN.value,
    suspected_cause: str = "",
    module_id: str | None = None,
    related_case_id: str | None = None,
    status: str = BugStatus.DRAFT.value,
    provenance: dict[str, Any] | None = None,
    auto_commit: bool = True,
) -> Bug:
    get_project_or_404(session, project_id)
    clean_title = redact_text(title.strip())
    if len(clean_title) < 3:
        raise ValidationError("Bug title must be at least 3 characters.")
    if module_id is not None:
        get_scoped_or_404(session, Module, project_id, module_id, "Module")
    if related_case_id is not None:
        get_scoped_or_404(session, TestCase, project_id, related_case_id, "Test case")

    clean_desc = redact_text(description.strip())
    clean_pre = redact_text(preconditions.strip())
    clean_steps = [redact_text(s.strip()) for s in (steps or []) if s.strip()]
    clean_exp = redact_text(expected.strip())
    clean_actual = (
        redact_text(actual.strip()) if actual.strip() else "Unknown (not provided by tester)"
    )
    clean_sev_rat = redact_text(severity_rationale.strip())
    clean_pri_rat = redact_text(priority_rationale.strip())
    clean_cause = redact_text(suspected_cause.strip())
    missing = compute_missing_bug_fields(
        actual=clean_actual,
        expected=clean_exp,
        steps=clean_steps,
        environment_label=environment_label,
        build_label=build_label,
        reproducibility=reproducibility,
    )

    display_id = next_display_id(session, project_id, "bug", "BUG")
    bug = Bug(
        project_id=project_id,
        display_id=display_id,
        module_id=module_id,
        title=clean_title,
        description=clean_desc,
        preconditions=clean_pre,
        steps_json=clean_steps,
        expected=clean_exp,
        actual=clean_actual,
        environment_label=environment_label.strip(),
        build_label=build_label.strip(),
        severity=severity,
        severity_rationale=clean_sev_rat,
        priority=priority,
        priority_rationale=clean_pri_rat,
        status=status,
        reproducibility=reproducibility,
        suspected_cause=clean_cause,
        missing_fields_json=missing,
        related_case_id=related_case_id,
        provenance_json=provenance or {"origin": "manual"},
        version=1,
    )
    session.add(bug)
    session.flush()
    session.add(
        BugEvent(
            project_id=project_id,
            bug_id=bug.id,
            from_status="",
            to_status=status,
            note="Created defect record.",
        )
    )
    record_audit_event(
        session,
        project_id=project_id,
        event_type="bug_created",
        object_type="bug",
        object_id=bug.id,
        details={"display_id": display_id, "severity": severity, "priority": priority},
    )
    if auto_commit:
        session.commit()
        session.refresh(bug)
    return bug


def update_bug(
    session: Session,
    project_id: str,
    bug_id: str,
    *,
    expected_version: int,
    title: str | None = None,
    description: str | None = None,
    preconditions: str | None = None,
    steps: list[str] | None = None,
    expected: str | None = None,
    actual: str | None = None,
    environment_label: str | None = None,
    build_label: str | None = None,
    severity: str | None = None,
    severity_rationale: str | None = None,
    priority: str | None = None,
    priority_rationale: str | None = None,
    reproducibility: str | None = None,
    suspected_cause: str | None = None,
    retest_note: str | None = None,
    module_id: str | None = None,
) -> Bug:
    bug = get_scoped_or_404(session, Bug, project_id, bug_id, "Bug")
    if bug.version != expected_version:
        raise ConflictError(
            f"Bug version conflict (expected {expected_version}, current {bug.version})."
        )
    if module_id is not None:
        get_scoped_or_404(session, Module, project_id, module_id, "Module")
        bug.module_id = module_id
    if title is not None:
        bug.title = redact_text(title.strip()) or bug.title
    if description is not None:
        bug.description = redact_text(description.strip())
    if preconditions is not None:
        bug.preconditions = redact_text(preconditions.strip())
    if steps is not None:
        bug.steps_json = [redact_text(s.strip()) for s in steps if s.strip()]
    if expected is not None:
        bug.expected = redact_text(expected.strip())
    if actual is not None:
        bug.actual = redact_text(actual.strip()) or "Unknown (not provided by tester)"
    if environment_label is not None:
        bug.environment_label = environment_label.strip()
    if build_label is not None:
        bug.build_label = build_label.strip()
    if severity is not None:
        bug.severity = severity
    if severity_rationale is not None:
        bug.severity_rationale = redact_text(severity_rationale.strip())
    if priority is not None:
        bug.priority = priority
    if priority_rationale is not None:
        bug.priority_rationale = redact_text(priority_rationale.strip())
    if reproducibility is not None:
        bug.reproducibility = reproducibility
    if suspected_cause is not None:
        bug.suspected_cause = redact_text(suspected_cause.strip())
    if retest_note is not None:
        bug.retest_note = redact_text(retest_note.strip())

    bug.missing_fields_json = compute_missing_bug_fields(
        actual=bug.actual,
        expected=bug.expected,
        steps=bug.steps_json,
        environment_label=bug.environment_label,
        build_label=bug.build_label,
        reproducibility=bug.reproducibility,
    )
    bug.version += 1
    bug.updated_at = utc_now()
    session.commit()
    session.refresh(bug)
    return bug


def transition_bug(
    session: Session,
    project_id: str,
    bug_id: str,
    *,
    expected_version: int,
    to_status: str,
    note: str = "",
) -> Bug:
    bug = get_scoped_or_404(session, Bug, project_id, bug_id, "Bug")
    if bug.version != expected_version:
        raise ConflictError(
            f"Bug version conflict (expected {expected_version}, current {bug.version})."
        )
    try:
        current = BugStatus(bug.status)
        target = BugStatus(to_status)
    except ValueError as exc:
        raise ValidationError(f"Invalid bug status '{to_status}'.") from exc

    allowed = ALLOWED_BUG_TRANSITIONS.get(current, set())
    if target not in allowed:
        raise ValidationError(
            f"Transition from '{current.value}' to '{target.value}' is not allowed."
        )
    if target in {BugStatus.DEFERRED, BugStatus.REJECTED, BugStatus.DUPLICATE} and not note.strip():
        raise ValidationError(
            f"A rationale note is required when transitioning to '{target.value}'."
        )

    old_status = bug.status
    bug.status = target.value
    if note.strip():
        bug.retest_note = note.strip()
    bug.version += 1
    bug.updated_at = utc_now()
    session.add(
        BugEvent(
            project_id=project_id,
            bug_id=bug.id,
            from_status=old_status,
            to_status=target.value,
            note=note.strip(),
        )
    )
    record_audit_event(
        session,
        project_id=project_id,
        event_type="bug_transitioned",
        object_type="bug",
        object_id=bug.id,
        details={"display_id": bug.display_id, "from": old_status, "to": target.value},
    )
    session.commit()
    session.refresh(bug)
    return bug


def list_bugs(
    session: Session,
    project_id: str,
    *,
    search: str = "",
    status: str | None = None,
    severity: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Bug], int]:
    get_project_or_404(session, project_id)
    stmt = select(Bug).where(Bug.project_id == project_id, Bug.archived_at.is_(None))
    if status:
        stmt = stmt.where(Bug.status == status)
    if severity:
        stmt = stmt.where(Bug.severity == severity)
    if search.strip():
        like = f"%{search.strip()}%"
        stmt = stmt.where((Bug.display_id.ilike(like)) | (Bug.title.ilike(like)))
    total = int(session.execute(select(func.count()).select_from(stmt.subquery())).scalar_one())
    items = list(
        session.execute(stmt.order_by(Bug.updated_at.desc()).limit(limit).offset(offset))
        .scalars()
        .all()
    )
    return items, total


def serialize_bug(bug: Bug) -> dict[str, Any]:
    return {
        "id": bug.id,
        "project_id": bug.project_id,
        "display_id": bug.display_id,
        "module_id": bug.module_id,
        "title": bug.title,
        "description": bug.description,
        "preconditions": bug.preconditions,
        "steps": bug.steps_json,
        "expected": bug.expected,
        "actual": bug.actual,
        "environment_label": bug.environment_label,
        "build_label": bug.build_label,
        "severity": bug.severity,
        "severity_rationale": bug.severity_rationale,
        "priority": bug.priority,
        "priority_rationale": bug.priority_rationale,
        "status": bug.status,
        "reproducibility": bug.reproducibility,
        "suspected_cause": bug.suspected_cause,
        "missing_fields": bug.missing_fields_json,
        "retest_note": bug.retest_note,
        "related_case_id": bug.related_case_id,
        "provenance": bug.provenance_json,
        "version": bug.version,
        "created_at": bug.created_at.isoformat(),
        "updated_at": bug.updated_at.isoformat(),
    }
