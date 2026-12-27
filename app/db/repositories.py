"""Scoped DB repository helpers: counters, ownership enforcement, and audit events."""

from __future__ import annotations

from typing import Any, TypeVar

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AuditEvent, Project, ProjectCounter
from app.domain.enums import NotFoundError
from app.policy.redaction import redact_mapping

ModelT = TypeVar("ModelT")


def next_display_id(session: Session, project_id: str, entity_type: str, prefix: str) -> str:
    """Allocate the next sequential project-scoped display ID inside the current transaction."""
    counter = session.execute(
        select(ProjectCounter).where(
            ProjectCounter.project_id == project_id,
            ProjectCounter.entity_type == entity_type,
        )
    ).scalar_one_or_none()
    if counter is None:
        counter = ProjectCounter(project_id=project_id, entity_type=entity_type, last_value=1)
        session.add(counter)
        session.flush()
    else:
        counter.last_value += 1
        session.flush()
    return f"{prefix}-{counter.last_value:03d}"


def get_project_or_404(session: Session, project_id: str) -> Project:
    project = session.get(Project, project_id)
    if project is None:
        raise NotFoundError("Project not found.")
    return project


def get_scoped_or_404(
    session: Session,
    model: type[ModelT],
    project_id: str,
    record_id: str,
    label: str = "Record",
) -> ModelT:
    """Fetch a project-owned entity; reject cross-project IDs with 404."""
    record = session.execute(
        select(model).where(
            getattr(model, "id") == record_id,  # noqa: B009
            getattr(model, "project_id") == project_id,  # noqa: B009
        )
    ).scalar_one_or_none()
    if record is None:
        raise NotFoundError(f"{label} not found in this project.")
    return record


def record_audit_event(
    session: Session,
    *,
    project_id: str | None,
    event_type: str,
    object_type: str = "",
    object_id: str = "",
    actor_label: str = "tester",
    details: dict[str, Any] | None = None,
) -> AuditEvent:
    event = AuditEvent(
        project_id=project_id,
        event_type=event_type,
        actor_label=actor_label,
        object_type=object_type,
        object_id=object_id,
        sanitized_details_json=redact_mapping(details or {}),
    )
    session.add(event)
    return event
