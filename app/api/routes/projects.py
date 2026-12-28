"""Projects, modules, environments, and builds endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.api.routes.common import _envelope
from app.api.schemas import (
    BuildCreate,
    EnvironmentCreate,
    ModuleCreate,
    ModuleUpdate,
    ProjectCreate,
    ProjectUpdate,
)
from app.db.repositories import get_project_or_404
from app.db.session import get_db
from app.services.projects import (
    build_delete_confirmation_token,
    create_build,
    create_environment,
    create_module,
    create_project,
    delete_project,
    list_builds,
    list_environments,
    list_modules,
    list_projects,
    project_scope_summary,
    update_module,
    update_project,
)

router = APIRouter()

# ---- Projects, Modules, Environments, Builds ----


def _serialize_project(p: Any) -> dict[str, Any]:
    return {
        "id": p.id,
        "name": p.name,
        "key": p.key,
        "description": p.description,
        "timezone": p.timezone,
        "data_policy_note": p.data_policy_note,
        "scope_acknowledged": p.scope_acknowledged,
        "scope_acknowledged_at": p.scope_acknowledged_at.isoformat()
        if p.scope_acknowledged_at
        else None,
        "version": p.version,
        "archived_at": p.archived_at.isoformat() if p.archived_at else None,
        "created_at": p.created_at.isoformat(),
        "updated_at": p.updated_at.isoformat(),
    }


@router.get("/projects")
def api_list_projects(
    request: Request,
    include_archived: bool = False,
    search: str = "",
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    projects = list_projects(session, include_archived=include_archived, search=search)
    return _envelope([_serialize_project(p) for p in projects], request)


@router.post("/projects", status_code=status.HTTP_201_CREATED)
def api_create_project(
    body: ProjectCreate,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    project = create_project(
        session,
        name=body.name,
        key=body.key,
        description=body.description,
        timezone=body.timezone,
        data_policy_note=body.data_policy_note,
        scope_acknowledged=body.scope_acknowledged,
    )
    return _envelope(_serialize_project(project), request)


@router.get("/projects/{project_id}")
def api_get_project(
    project_id: str,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    project = get_project_or_404(session, project_id)
    return _envelope(_serialize_project(project), request)


@router.patch("/projects/{project_id}")
def api_update_project(
    project_id: str,
    body: ProjectUpdate,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    project = update_project(
        session,
        project_id,
        expected_version=body.expected_version,
        name=body.name,
        description=body.description,
        timezone=body.timezone,
        data_policy_note=body.data_policy_note,
        scope_acknowledged=body.scope_acknowledged,
        archived=body.archived,
    )
    return _envelope(_serialize_project(project), request)


@router.get("/projects/{project_id}/delete-preview")
def api_project_delete_preview(
    project_id: str,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    project = get_project_or_404(session, project_id)
    return _envelope(
        {
            "project_id": project.id,
            "key": project.key,
            "confirmation_token": build_delete_confirmation_token(project),
            "impact_counts": project_scope_summary(session, project_id),
        },
        request,
    )


@router.delete("/projects/{project_id}")
def api_delete_project(
    project_id: str,
    request: Request,
    confirmation_token: str = Query(..., min_length=8),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    return _envelope(delete_project(session, project_id, confirmation_token), request)


@router.get("/projects/{project_id}/modules")
def api_list_modules(
    project_id: str,
    request: Request,
    include_archived: bool = False,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    mods = list_modules(session, project_id, include_archived=include_archived)
    return _envelope(
        [
            {
                "id": m.id,
                "project_id": m.project_id,
                "parent_id": m.parent_id,
                "name": m.name,
                "description": m.description,
                "version": m.version,
                "archived_at": m.archived_at.isoformat() if m.archived_at else None,
            }
            for m in mods
        ],
        request,
    )


@router.post("/projects/{project_id}/modules", status_code=status.HTTP_201_CREATED)
def api_create_module(
    project_id: str,
    body: ModuleCreate,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    m = create_module(
        session, project_id, name=body.name, description=body.description, parent_id=body.parent_id
    )
    return _envelope(
        {
            "id": m.id,
            "project_id": m.project_id,
            "parent_id": m.parent_id,
            "name": m.name,
            "description": m.description,
            "version": m.version,
        },
        request,
    )


@router.patch("/projects/{project_id}/modules/{module_id}")
def api_update_module(
    project_id: str,
    module_id: str,
    body: ModuleUpdate,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    m = update_module(
        session,
        project_id,
        module_id,
        expected_version=body.expected_version,
        name=body.name,
        description=body.description,
        parent_id=body.parent_id,
        archived=body.archived,
    )
    return _envelope(
        {
            "id": m.id,
            "project_id": m.project_id,
            "parent_id": m.parent_id,
            "name": m.name,
            "description": m.description,
            "version": m.version,
            "archived_at": m.archived_at.isoformat() if m.archived_at else None,
        },
        request,
    )


@router.get("/projects/{project_id}/environments")
def api_list_environments(
    project_id: str,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    envs = list_environments(session, project_id)
    return _envelope(
        [
            {
                "id": e.id,
                "name": e.name,
                "kind": e.kind,
                "base_url": e.base_url,
                "allowed_origins": e.allowed_origins_json,
                "allowed_paths": e.allowed_paths_json,
                "allow_mutations": e.allow_mutations,
                "authorization_note": e.authorization_note,
            }
            for e in envs
        ],
        request,
    )


@router.post("/projects/{project_id}/environments", status_code=status.HTTP_201_CREATED)
def api_create_environment(
    project_id: str,
    body: EnvironmentCreate,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    e = create_environment(
        session,
        project_id,
        name=body.name,
        kind=body.kind.value,
        base_url=body.base_url,
        allowed_origins=body.allowed_origins,
        allowed_paths=body.allowed_paths,
        allow_mutations=body.allow_mutations,
        authorization_note=body.authorization_note,
    )
    return _envelope(
        {
            "id": e.id,
            "name": e.name,
            "kind": e.kind,
            "base_url": e.base_url,
            "allow_mutations": e.allow_mutations,
            "authorization_note": e.authorization_note,
        },
        request,
    )


@router.get("/projects/{project_id}/builds")
def api_list_builds(
    project_id: str,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    builds = list_builds(session, project_id)
    return _envelope(
        [
            {
                "id": b.id,
                "environment_id": b.environment_id,
                "label": b.label,
                "change_notes": b.change_notes,
                "created_at": b.created_at.isoformat(),
            }
            for b in builds
        ],
        request,
    )


@router.post("/projects/{project_id}/builds", status_code=status.HTTP_201_CREATED)
def api_create_build(
    project_id: str,
    body: BuildCreate,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    b = create_build(
        session,
        project_id,
        environment_id=body.environment_id,
        label=body.label,
        change_notes=body.change_notes,
    )
    return _envelope(
        {
            "id": b.id,
            "environment_id": b.environment_id,
            "label": b.label,
            "change_notes": b.change_notes,
        },
        request,
    )


