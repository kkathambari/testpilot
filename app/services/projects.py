"""Project, module, environment, build, and Phase 1 dashboard services."""

from __future__ import annotations

import hashlib
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import (
    AuditEvent,
    Bug,
    Build,
    Environment,
    Job,
    Module,
    Project,
    Requirement,
    SourceDocument,
    TestCase,
)
from app.db.repositories import get_project_or_404, get_scoped_or_404, record_audit_event
from app.domain.enums import (
    BugStatus,
    CaseLifecycle,
    ConflictError,
    ValidationError,
)
from app.domain.time_utils import utc_now
from app.policy.scope import validate_environment_policy


def _normalize_key(raw_key: str) -> str:
    cleaned = "".join(ch for ch in raw_key.upper().strip() if ch.isalnum() or ch in {"_", "-"})
    if len(cleaned) < 2 or len(cleaned) > 32:
        raise ValidationError("Project key must be 2–32 alphanumeric characters (A-Z, 0-9, -, _).")
    return cleaned


def list_projects(
    session: Session, *, include_archived: bool = False, search: str = ""
) -> list[Project]:
    stmt = select(Project).order_by(Project.updated_at.desc())
    if not include_archived:
        stmt = stmt.where(Project.archived_at.is_(None))
    if search.strip():
        like = f"%{search.strip()}%"
        stmt = stmt.where((Project.name.ilike(like)) | (Project.key.ilike(like)))
    return list(session.execute(stmt).scalars().all())


def create_project(
    session: Session,
    *,
    name: str,
    key: str,
    description: str = "",
    timezone: str = "Asia/Kolkata",
    data_policy_note: str = "",
    scope_acknowledged: bool = False,
) -> Project:
    clean_name = name.strip()
    if not clean_name:
        raise ValidationError("Project name is required.")
    norm_key = _normalize_key(key)
    exists = session.execute(select(Project).where(Project.key == norm_key)).scalar_one_or_none()
    if exists is not None:
        raise ConflictError(f"Project key '{norm_key}' is already in use.")

    project = Project(
        name=clean_name,
        key=norm_key,
        description=description.strip(),
        timezone=timezone.strip() or "Asia/Kolkata",
        data_policy_note=data_policy_note.strip(),
        scope_acknowledged=scope_acknowledged,
        scope_acknowledged_at=utc_now() if scope_acknowledged else None,
    )
    session.add(project)
    session.flush()
    record_audit_event(
        session,
        project_id=project.id,
        event_type="project_created",
        object_type="project",
        object_id=project.id,
        details={"key": project.key, "name": project.name},
    )
    session.commit()
    session.refresh(project)
    return project


def update_project(
    session: Session,
    project_id: str,
    *,
    expected_version: int,
    name: str | None = None,
    description: str | None = None,
    timezone: str | None = None,
    data_policy_note: str | None = None,
    scope_acknowledged: bool | None = None,
    archived: bool | None = None,
) -> Project:
    project = get_project_or_404(session, project_id)
    if project.version != expected_version:
        raise ConflictError(
            f"Project was modified (expected version {expected_version}, current {project.version}). Reload and retry."
        )
    if name is not None:
        clean_name = name.strip()
        if not clean_name:
            raise ValidationError("Project name cannot be empty.")
        project.name = clean_name
    if description is not None:
        project.description = description.strip()
    if timezone is not None:
        project.timezone = timezone.strip() or "Asia/Kolkata"
    if data_policy_note is not None:
        project.data_policy_note = data_policy_note.strip()
    if scope_acknowledged is not None:
        project.scope_acknowledged = scope_acknowledged
        if scope_acknowledged and project.scope_acknowledged_at is None:
            project.scope_acknowledged_at = utc_now()
    if archived is not None:
        project.archived_at = utc_now() if archived else None
    project.version += 1
    project.updated_at = utc_now()
    record_audit_event(
        session,
        project_id=project.id,
        event_type="project_updated",
        object_type="project",
        object_id=project.id,
        details={"version": project.version, "archived": bool(project.archived_at)},
    )
    session.commit()
    session.refresh(project)
    return project


def build_delete_confirmation_token(project: Project) -> str:
    raw = f"delete:{project.id}:{project.key}:{project.version}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def project_scope_summary(session: Session, project_id: str) -> dict[str, int]:
    get_project_or_404(session, project_id)
    return {
        "modules": int(
            session.execute(
                select(func.count(Module.id)).where(Module.project_id == project_id)
            ).scalar_one()
        ),
        "sources": int(
            session.execute(
                select(func.count(SourceDocument.id)).where(SourceDocument.project_id == project_id)
            ).scalar_one()
        ),
        "requirements": int(
            session.execute(
                select(func.count(Requirement.id)).where(Requirement.project_id == project_id)
            ).scalar_one()
        ),
        "test_cases": int(
            session.execute(
                select(func.count(TestCase.id)).where(TestCase.project_id == project_id)
            ).scalar_one()
        ),
        "bugs": int(
            session.execute(
                select(func.count(Bug.id)).where(Bug.project_id == project_id)
            ).scalar_one()
        ),
    }


def delete_project(session: Session, project_id: str, confirmation_token: str) -> dict[str, Any]:
    project = get_project_or_404(session, project_id)
    expected = build_delete_confirmation_token(project)
    if confirmation_token != expected:
        raise ValidationError(
            "Invalid delete confirmation token. Request the project scope preview first.",
            code="invalid_confirmation_token",
        )
    summary = project_scope_summary(session, project_id)
    key = project.key
    session.delete(project)
    record_audit_event(
        session,
        project_id=None,
        event_type="project_deleted",
        object_type="project",
        object_id=project_id,
        details={"key": key, "deleted_counts": summary},
    )
    session.commit()
    return {"deleted_project_id": project_id, "key": key, "deleted_counts": summary}


def create_module(
    session: Session,
    project_id: str,
    *,
    name: str,
    description: str = "",
    parent_id: str | None = None,
) -> Module:
    get_project_or_404(session, project_id)
    clean_name = name.strip()
    if not clean_name:
        raise ValidationError("Module name is required.")
    if parent_id is not None:
        get_scoped_or_404(session, Module, project_id, parent_id, "Parent module")
    dup = session.execute(
        select(Module).where(
            Module.project_id == project_id,
            Module.parent_id == parent_id,
            Module.name == clean_name,
        )
    ).scalar_one_or_none()
    if dup is not None:
        raise ConflictError(f"Module '{clean_name}' already exists under this parent.")
    mod = Module(
        project_id=project_id,
        parent_id=parent_id,
        name=clean_name,
        description=description.strip(),
    )
    session.add(mod)
    session.commit()
    session.refresh(mod)
    return mod


def list_modules(
    session: Session, project_id: str, *, include_archived: bool = False
) -> list[Module]:
    get_project_or_404(session, project_id)
    stmt = select(Module).where(Module.project_id == project_id).order_by(Module.name.asc())
    if not include_archived:
        stmt = stmt.where(Module.archived_at.is_(None))
    return list(session.execute(stmt).scalars().all())


def update_module(
    session: Session,
    project_id: str,
    module_id: str,
    *,
    expected_version: int,
    name: str | None = None,
    description: str | None = None,
    parent_id: str | None = None,
    archived: bool | None = None,
) -> Module:
    mod = get_scoped_or_404(session, Module, project_id, module_id, "Module")
    if mod.version != expected_version:
        raise ConflictError("Module version conflict. Reload and retry.")
    if parent_id is not None:
        if parent_id == module_id:
            raise ValidationError("Module cannot be its own parent.")
        # Cycle check
        cursor_id: str | None = parent_id
        visited: set[str] = {module_id}
        while cursor_id is not None:
            if cursor_id in visited:
                raise ValidationError("Moving module here would create a cycle.")
            visited.add(cursor_id)
            parent = get_scoped_or_404(session, Module, project_id, cursor_id, "Parent module")
            cursor_id = parent.parent_id
        mod.parent_id = parent_id
    if name is not None:
        mod.name = name.strip() or mod.name
    if description is not None:
        mod.description = description.strip()
    if archived is not None:
        mod.archived_at = utc_now() if archived else None
    mod.version += 1
    mod.updated_at = utc_now()
    session.commit()
    session.refresh(mod)
    return mod


def create_environment(
    session: Session,
    project_id: str,
    *,
    name: str,
    kind: str,
    base_url: str = "",
    allowed_origins: list[str] | None = None,
    allowed_paths: list[str] | None = None,
    allow_mutations: bool = False,
    authorization_note: str = "",
) -> Environment:
    get_project_or_404(session, project_id)
    validate_environment_policy(kind, base_url, allow_production=False)
    clean_name = name.strip()
    if not clean_name:
        raise ValidationError("Environment name is required.")
    dup = session.execute(
        select(Environment).where(
            Environment.project_id == project_id, Environment.name == clean_name
        )
    ).scalar_one_or_none()
    if dup is not None:
        raise ConflictError(f"Environment '{clean_name}' already exists in this project.")
    env = Environment(
        project_id=project_id,
        name=clean_name,
        kind=kind,
        base_url=base_url.strip(),
        allowed_origins_json=allowed_origins or [],
        allowed_paths_json=allowed_paths or [],
        allow_mutations=allow_mutations,
        authorization_note=authorization_note.strip(),
    )
    session.add(env)
    session.commit()
    session.refresh(env)
    return env


def list_environments(session: Session, project_id: str) -> list[Environment]:
    get_project_or_404(session, project_id)
    return list(
        session.execute(
            select(Environment)
            .where(Environment.project_id == project_id, Environment.archived_at.is_(None))
            .order_by(Environment.name.asc())
        )
        .scalars()
        .all()
    )


def create_build(
    session: Session,
    project_id: str,
    *,
    environment_id: str,
    label: str,
    change_notes: str = "",
) -> Build:
    get_project_or_404(session, project_id)
    get_scoped_or_404(session, Environment, project_id, environment_id, "Environment")
    clean_label = label.strip()
    if not clean_label:
        raise ValidationError("Build label is required.")
    dup = session.execute(
        select(Build).where(Build.environment_id == environment_id, Build.label == clean_label)
    ).scalar_one_or_none()
    if dup is not None:
        raise ConflictError(f"Build '{clean_label}' already exists for this environment.")
    build = Build(
        project_id=project_id,
        environment_id=environment_id,
        label=clean_label,
        change_notes=change_notes.strip(),
    )
    session.add(build)
    session.commit()
    session.refresh(build)
    return build


def list_builds(session: Session, project_id: str) -> list[Build]:
    get_project_or_404(session, project_id)
    return list(
        session.execute(
            select(Build).where(Build.project_id == project_id).order_by(Build.created_at.desc())
        )
        .scalars()
        .all()
    )


def get_project_metrics(session: Session, project_id: str) -> dict[str, Any]:
    """Phase 1 dashboard metrics (FR-110) — computed strictly from SQLite records."""
    get_project_or_404(session, project_id)

    sources_count = int(
        session.execute(
            select(func.count(SourceDocument.id)).where(SourceDocument.project_id == project_id)
        ).scalar_one()
    )
    reqs_count = int(
        session.execute(
            select(func.count(Requirement.id)).where(
                Requirement.project_id == project_id, Requirement.archived_at.is_(None)
            )
        ).scalar_one()
    )
    draft_cases = int(
        session.execute(
            select(func.count(TestCase.id)).where(
                TestCase.project_id == project_id,
                TestCase.lifecycle == CaseLifecycle.DRAFT.value,
                TestCase.archived_at.is_(None),
            )
        ).scalar_one()
    )
    approved_cases = int(
        session.execute(
            select(func.count(TestCase.id)).where(
                TestCase.project_id == project_id,
                TestCase.lifecycle == CaseLifecycle.APPROVED.value,
                TestCase.archived_at.is_(None),
            )
        ).scalar_one()
    )
    draft_bugs = int(
        session.execute(
            select(func.count(Bug.id)).where(
                Bug.project_id == project_id,
                Bug.status == BugStatus.DRAFT.value,
                Bug.archived_at.is_(None),
            )
        ).scalar_one()
    )
    total_bugs = int(
        session.execute(
            select(func.count(Bug.id)).where(
                Bug.project_id == project_id, Bug.archived_at.is_(None)
            )
        ).scalar_one()
    )
    recent_events = list(
        session.execute(
            select(AuditEvent)
            .where(AuditEvent.project_id == project_id)
            .order_by(AuditEvent.created_at.desc())
            .limit(15)
        )
        .scalars()
        .all()
    )
    recent_jobs = list(
        session.execute(
            select(Job)
            .where(Job.project_id == project_id)
            .order_by(Job.created_at.desc())
            .limit(10)
        )
        .scalars()
        .all()
    )
    return {
        "counts": {
            "sources": sources_count,
            "requirements": reqs_count,
            "test_cases_total": draft_cases + approved_cases,
            "test_cases_draft": draft_cases,
            "test_cases_approved": approved_cases,
            "bugs_total": total_bugs,
            "bugs_draft": draft_bugs,
        },
        "recent_activity": [
            {
                "id": ev.id,
                "event_type": ev.event_type,
                "object_type": ev.object_type,
                "object_id": ev.object_id,
                "details": ev.sanitized_details_json,
                "created_at": ev.created_at.isoformat(),
            }
            for ev in recent_events
        ],
        "recent_jobs": [
            {
                "id": job.id,
                "kind": job.kind,
                "state": job.state,
                "progress": job.progress,
                "progress_message": job.progress_message,
                "error_code": job.error_code,
                "error_message": job.error_message,
                "created_at": job.created_at.isoformat(),
            }
            for job in recent_jobs
        ],
    }
