"""FastAPI routes for TestPilot AI (Phase 1 complete + gated stubs for Phases 2–4)."""

from __future__ import annotations

import shutil
from typing import Any

from fastapi import APIRouter, Depends, File, Header, Query, Request, UploadFile, status
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.provider import build_provider
from app.api.auth import require_token
from app.api.schemas import (
    AnalyzeRequest,
    BugCreate,
    BugTransitionRequest,
    BugUpdate,
    BuildCreate,
    CaseApprovalRequest,
    CaseBulkActionRequest,
    CaseCreate,
    CaseUpdate,
    ChatMessageCreate,
    ChatSessionCreate,
    DraftBugAIRequest,
    EnvironmentCreate,
    ExportRequest,
    GenerateCasesRequest,
    ModuleCreate,
    ModuleUpdate,
    PastedSourceCreate,
    ProjectCreate,
    ProjectUpdate,
    RequirementCreate,
    RequirementUpdate,
    SettingsUpdate,
)
from app.config import Settings, get_settings
from app.db.models import (
    AppSetting,
    Bug,
    CaseRevision,
    ChatMessage,
    ChatSession,
    ExportRecord,
    Job,
    Requirement,
    RequirementRevision,
    SourceDocument,
    TestCase,
)
from app.db.repositories import get_project_or_404, get_scoped_or_404
from app.db.session import check_db_integrity, get_db, get_migration_revision
from app.domain.enums import (
    CapabilityUnavailableError,
    JobKind,
    NotFoundError,
    ValidationError,
)
from app.evidence.storage import read_bytes_safe
from app.jobs.queue import enqueue_job, request_cancel_job, serialize_job
from app.jobs.worker import execute_job
from app.policy.redaction import redact_text
from app.services.bugs import (
    create_bug,
    find_similar_bugs,
    list_bugs,
    serialize_bug,
    transition_bug,
    update_bug,
)
from app.services.cases import (
    approve_case,
    create_case,
    discard_case_draft,
    find_duplicate_candidates,
    get_case_revisions,
    get_linked_requirement_display_ids,
    list_cases,
    revise_case,
    serialize_case,
)
from app.services.exports import generate_export
from app.services.projects import (
    build_delete_confirmation_token,
    create_build,
    create_environment,
    create_module,
    create_project,
    delete_project,
    get_project_metrics,
    list_builds,
    list_environments,
    list_modules,
    list_projects,
    project_scope_summary,
    update_module,
    update_project,
)
from app.services.sources_reqs import (
    create_pasted_source,
    create_requirement,
    create_uploaded_source,
    list_requirements,
    list_sources,
    update_requirement,
)

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_token)])


def _envelope(
    data: Any, request: Request, extra_meta: dict[str, Any] | None = None
) -> dict[str, Any]:
    meta: dict[str, Any] = {"request_id": getattr(request.state, "request_id", "")}
    if extra_meta:
        meta.update(extra_meta)
    return {"data": data, "meta": meta}


def _get_effective_model(session: Session, settings: Settings, *, task: str = "") -> str:
    if task in {"mentor_answer", "draft_bug"} and settings.ai_mentor_model.strip():
        return settings.ai_mentor_model.strip()
    row = session.get(AppSetting, "ollama_model")
    if row and isinstance(row.typed_value_json.get("value"), str):
        val = str(row.typed_value_json["value"]).strip()
        if val:
            return val
    return settings.ollama_model


def _submit_job(
    session: Session,
    settings: Settings,
    request: Request,
    *,
    project_id: str,
    kind: str,
    input_ref: dict[str, Any],
    idempotency_key: str | None,
) -> Job:
    job = enqueue_job(
        session,
        project_id=project_id,
        kind=kind,
        input_ref=input_ref,
        idempotency_key=idempotency_key,
        request_id=getattr(request.state, "request_id", ""),
    )
    if settings.inline_jobs and job.state == "queued":
        provider = build_provider(settings)
        execute_job(session, job, provider)
        session.refresh(job)
    return job


# ---- Health & Settings ----


@router.get("/health")
def health_detail(
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    model_name = _get_effective_model(session, settings)
    provider = build_provider(settings)
    ai_health = provider.health(model_override=model_name)
    disk = shutil.disk_usage(settings.resolved_data_dir)
    from app.policy.memory import get_memory_snapshot

    warn_pct, susp_pct, shut_pct = settings.effective_memory_thresholds()
    mem_snap = get_memory_snapshot(
        warn_pct=warn_pct,
        suspend_pct=susp_pct,
        shutdown_pct=shut_pct,
    )
    last_job = session.execute(
        select(Job).where(Job.heartbeat_at.is_not(None)).order_by(Job.heartbeat_at.desc()).limit(1)
    ).scalar_one_or_none()
    return _envelope(
        {
            "api_status": "ok",
            "db_integrity_ok": check_db_integrity(session),
            "db_migration": get_migration_revision(session) or "untracked",
            "disk_free_gb": round(disk.free / (1024**3), 2),
            "memory": {
                **mem_snap.to_dict(),
                "profile": settings.effective_memory_profile_spec(),
            },
            "screenshot_mask_sensitive": settings.screenshot_mask_sensitive,
            "ollama": {
                "provider": ai_health.provider,
                "reachable": ai_health.reachable,
                "model": ai_health.model,
                "model_installed": ai_health.model_installed,
                "model_digest": ai_health.model_digest,
                "installed_models": ai_health.installed_models,
                "message": ai_health.message,
            },
            "worker": {
                "last_heartbeat_at": (
                    last_job.heartbeat_at.isoformat()
                    if last_job and last_job.heartbeat_at
                    else None
                ),
                "inline_mode": settings.inline_jobs,
            },
            "capabilities": settings.capabilities(),
        },
        request,
    )


@router.get("/settings")
def get_preferences(
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    batch_row = session.get(AppSetting, "ai_case_batch")
    tz_row = session.get(AppSetting, "app_timezone")
    return _envelope(
        {
            "ollama_url": settings.ollama_url,
            "ollama_model": _get_effective_model(session, settings),
            "ai_provider": settings.ai_provider,
            "ai_context_tokens": settings.ai_context_tokens,
            "ai_timeout_seconds": settings.ai_timeout_seconds,
            "ai_case_batch": (
                int(batch_row.typed_value_json.get("value", settings.ai_case_batch))
                if batch_row
                else settings.ai_case_batch
            ),
            "app_timezone": (
                str(tz_row.typed_value_json.get("value", settings.app_timezone))
                if tz_row
                else settings.app_timezone
            ),
            "memory_profile": settings.effective_memory_profile_spec(),
            "screenshot_mask_sensitive": settings.screenshot_mask_sensitive,
            "screenshot_mask_selectors": settings.effective_screenshot_mask_selectors(),
            "capabilities": settings.capabilities(),
        },
        request,
    )


@router.patch("/settings")
def update_preferences(
    body: SettingsUpdate,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    if body.ollama_model is not None:
        val = body.ollama_model.strip()
        if not val:
            raise ValidationError("Model name cannot be empty.")
        row = session.get(AppSetting, "ollama_model") or AppSetting(key="ollama_model")
        row.typed_value_json = {"value": val}
        session.add(row)
    if body.ai_case_batch is not None:
        row = session.get(AppSetting, "ai_case_batch") or AppSetting(key="ai_case_batch")
        row.typed_value_json = {"value": body.ai_case_batch}
        session.add(row)
    if body.app_timezone is not None:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            ZoneInfo(body.app_timezone)
        except ZoneInfoNotFoundError as exc:
            raise ValidationError(f"Unknown timezone '{body.app_timezone}'.") from exc
        row = session.get(AppSetting, "app_timezone") or AppSetting(key="app_timezone")
        row.typed_value_json = {"value": body.app_timezone}
        session.add(row)
    session.commit()
    return get_preferences(request, session, settings)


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


# ---- Sources & Requirements ----


def _serialize_source(s: SourceDocument) -> dict[str, Any]:
    return {
        "id": s.id,
        "project_id": s.project_id,
        "source_group_id": s.source_group_id,
        "filename": s.filename,
        "mime_type": s.mime_type,
        "sha256": s.sha256,
        "size_bytes": s.size_bytes,
        "revision_no": s.revision_no,
        "page_count": s.page_count,
        "extraction_status": s.extraction_status,
        "extraction_error": s.extraction_error,
        "extracted_text": s.extracted_text,
        "created_at": s.created_at.isoformat(),
    }


@router.get("/projects/{project_id}/sources")
def api_list_sources(
    project_id: str,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    docs = list_sources(session, project_id)
    return _envelope([_serialize_source(d) for d in docs], request)


@router.get("/projects/{project_id}/sources/{source_id}")
def api_get_source(
    project_id: str,
    source_id: str,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    doc = get_scoped_or_404(session, SourceDocument, project_id, source_id, "Source document")
    return _envelope(_serialize_source(doc), request)


@router.post("/projects/{project_id}/sources/paste", status_code=status.HTTP_201_CREATED)
def api_paste_source(
    project_id: str,
    body: PastedSourceCreate,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    doc = create_pasted_source(
        session,
        settings,
        project_id,
        filename=body.filename,
        text=body.text,
        source_group_id=body.source_group_id,
    )
    return _envelope(_serialize_source(doc), request)


@router.post("/projects/{project_id}/sources/upload", status_code=status.HTTP_201_CREATED)
async def api_upload_source(
    project_id: str,
    request: Request,
    file: UploadFile = File(...),
    source_group_id: str | None = Query(default=None),
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    # Read with small extra cap so oversized uploads fail with 413 cleanly.
    data = await file.read(settings.max_upload_bytes + 1)
    doc = create_uploaded_source(
        session,
        settings,
        project_id,
        filename=file.filename or "upload.txt",
        data=data,
        source_group_id=source_group_id,
    )
    return _envelope(_serialize_source(doc), request)


def _serialize_requirement(req: Requirement, rev: RequirementRevision | None) -> dict[str, Any]:
    return {
        "id": req.id,
        "project_id": req.project_id,
        "module_id": req.module_id,
        "display_id": req.display_id,
        "title": req.title,
        "version": req.version,
        "current_revision_id": req.current_revision_id,
        "revision_no": rev.revision_no if rev else None,
        "content": rev.content if rev else "",
        "source_document_id": rev.source_document_id if rev else None,
        "source_locator": rev.source_locator if rev else "",
        "assumptions": rev.assumptions_json if rev else [],
        "questions": rev.questions_json if rev else [],
        "roles": rev.roles_json if rev else [],
        "preconditions": rev.preconditions_json if rev else [],
        "business_rules": rev.business_rules_json if rev else [],
        "dependencies": rev.dependencies_json if rev else [],
        "risk_areas": rev.risk_areas_json if rev else [],
        "approved_at": rev.approved_at.isoformat() if rev and rev.approved_at else None,
        "archived_at": req.archived_at.isoformat() if req.archived_at else None,
        "updated_at": req.updated_at.isoformat(),
    }


@router.get("/projects/{project_id}/requirements")
def api_list_requirements(
    project_id: str,
    request: Request,
    search: str = "",
    module_id: str | None = None,
    include_archived: bool = False,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    rows = list_requirements(
        session, project_id, search=search, module_id=module_id, include_archived=include_archived
    )
    return _envelope([_serialize_requirement(r, rev) for r, rev in rows], request)


@router.post("/projects/{project_id}/requirements", status_code=status.HTTP_201_CREATED)
def api_create_requirement(
    project_id: str,
    body: RequirementCreate,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    req, rev = create_requirement(
        session,
        project_id,
        title=body.title,
        content=body.content,
        module_id=body.module_id,
        source_document_id=body.source_document_id,
        source_locator=body.source_locator,
        assumptions=body.assumptions,
        questions=body.questions,
        roles=body.roles,
        preconditions=body.preconditions,
        business_rules=body.business_rules,
        dependencies=body.dependencies,
        risk_areas=body.risk_areas,
        approve=body.approve,
    )
    return _envelope(_serialize_requirement(req, rev), request)


@router.patch("/projects/{project_id}/requirements/{requirement_id}")
def api_update_requirement(
    project_id: str,
    requirement_id: str,
    body: RequirementUpdate,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    req, rev = update_requirement(
        session,
        project_id,
        requirement_id,
        expected_version=body.expected_version,
        title=body.title,
        content=body.content,
        module_id=body.module_id,
        source_locator=body.source_locator,
        assumptions=body.assumptions,
        questions=body.questions,
        roles=body.roles,
        preconditions=body.preconditions,
        business_rules=body.business_rules,
        dependencies=body.dependencies,
        risk_areas=body.risk_areas,
        approve=body.approve,
        archived=body.archived,
    )
    return _envelope(_serialize_requirement(req, rev), request)


# ---- Test Cases ----


@router.get("/projects/{project_id}/cases")
def api_list_cases(
    project_id: str,
    request: Request,
    search: str = "",
    module_id: str | None = None,
    case_type: str | None = None,
    priority: str | None = None,
    lifecycle: str | None = None,
    include_archived: bool = False,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    items, total = list_cases(
        session,
        project_id,
        search=search,
        module_id=module_id,
        case_type=case_type,
        priority=priority,
        lifecycle=lifecycle,
        include_archived=include_archived,
        limit=limit,
        offset=offset,
    )
    return _envelope(items, request, {"total": total, "limit": limit, "offset": offset})


@router.post("/projects/{project_id}/cases", status_code=status.HTTP_201_CREATED)
def api_create_case(
    project_id: str,
    body: CaseCreate,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    tc, rev, dups = create_case(
        session,
        project_id,
        title=body.title,
        case_type=body.case_type.value,
        priority=body.priority.value,
        preconditions=body.preconditions,
        steps=[s.model_dump() for s in body.steps],
        test_data=body.test_data,
        expected_summary=body.expected_summary,
        module_id=body.module_id,
        tags=body.tags,
        requirement_revision_ids=body.requirement_revision_ids,
        assumptions=body.assumptions,
        questions=body.questions,
        as_draft=body.as_draft,
        confirm_duplicate=body.confirm_duplicate,
    )
    req_ids = get_linked_requirement_display_ids(session, rev.id)
    return _envelope(serialize_case(tc, rev, req_ids), request, {"duplicate_warnings": dups})


@router.get("/projects/{project_id}/cases/{case_id}")
def api_get_case(
    project_id: str,
    case_id: str,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    tc = get_scoped_or_404(session, TestCase, project_id, case_id, "Test case")
    rev = session.get(CaseRevision, tc.current_revision_id) if tc.current_revision_id else None
    if rev is None:
        raise NotFoundError("Case revision not found.")
    req_ids = get_linked_requirement_display_ids(session, rev.id)
    dups = find_duplicate_candidates(session, project_id, rev.title, exclude_case_id=tc.id)
    return _envelope(serialize_case(tc, rev, req_ids), request, {"duplicate_warnings": dups})


@router.patch("/projects/{project_id}/cases/{case_id}")
def api_revise_case(
    project_id: str,
    case_id: str,
    body: CaseUpdate,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    tc, rev = revise_case(
        session,
        project_id,
        case_id,
        expected_version=body.expected_version,
        title=body.title,
        case_type=body.case_type.value if body.case_type else None,
        priority=body.priority.value if body.priority else None,
        preconditions=body.preconditions,
        steps=[s.model_dump() for s in body.steps] if body.steps is not None else None,
        test_data=body.test_data,
        expected_summary=body.expected_summary,
        module_id=body.module_id,
        tags=body.tags,
        requirement_revision_ids=body.requirement_revision_ids,
        assumptions=body.assumptions,
        questions=body.questions,
    )
    req_ids = get_linked_requirement_display_ids(session, rev.id)
    return _envelope(serialize_case(tc, rev, req_ids), request)


@router.get("/projects/{project_id}/cases/{case_id}/revisions")
def api_case_revisions(
    project_id: str,
    case_id: str,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    revs = get_case_revisions(session, project_id, case_id)
    return _envelope(
        [
            {
                "id": r.id,
                "revision_no": r.revision_no,
                "title": r.title,
                "case_type": r.case_type,
                "priority": r.priority,
                "review_status": r.review_status,
                "steps": r.steps_json,
                "expected_summary": r.expected_summary,
                "approved_at": r.approved_at.isoformat() if r.approved_at else None,
                "created_at": r.created_at.isoformat(),
            }
            for r in revs
        ],
        request,
    )


@router.post("/projects/{project_id}/cases/{case_id}/approve")
def api_approve_case(
    project_id: str,
    case_id: str,
    body: CaseApprovalRequest,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    tc, rev = approve_case(
        session,
        project_id,
        case_id,
        expected_version=body.expected_version,
        confirm_duplicate=body.confirm_duplicate,
    )
    req_ids = get_linked_requirement_display_ids(session, rev.id)
    return _envelope(serialize_case(tc, rev, req_ids), request)


@router.post("/projects/{project_id}/cases/{case_id}/discard")
def api_discard_case(
    project_id: str,
    case_id: str,
    body: CaseApprovalRequest,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    tc = discard_case_draft(session, project_id, case_id, expected_version=body.expected_version)
    return _envelope({"id": tc.id, "lifecycle": tc.lifecycle, "version": tc.version}, request)


@router.post("/projects/{project_id}/cases/bulk-action")
def api_bulk_case_action(
    project_id: str,
    body: CaseBulkActionRequest,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    succeeded: list[str] = []
    failed: list[dict[str, str]] = []
    for item in body.items:
        cid = str(item.get("case_id") or "")
        ver = int(item.get("expected_version") or 0)
        try:
            if body.action == "approve":
                approve_case(
                    session,
                    project_id,
                    cid,
                    expected_version=ver,
                    confirm_duplicate=body.confirm_duplicate,
                )
            else:
                discard_case_draft(session, project_id, cid, expected_version=ver)
            succeeded.append(cid)
        except Exception as exc:
            session.rollback()
            failed.append({"case_id": cid, "error": getattr(exc, "message", "Action failed.")})
    return _envelope({"succeeded": succeeded, "failed": failed}, request)


# ---- Bugs ----


@router.get("/projects/{project_id}/bugs")
def api_list_bugs(
    project_id: str,
    request: Request,
    search: str = "",
    status_filter: str | None = Query(default=None, alias="status"),
    severity: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    bugs, total = list_bugs(
        session,
        project_id,
        search=search,
        status=status_filter,
        severity=severity,
        limit=limit,
        offset=offset,
    )
    return _envelope(
        [serialize_bug(b) for b in bugs],
        request,
        {"total": total, "limit": limit, "offset": offset},
    )


@router.post("/projects/{project_id}/bugs", status_code=status.HTTP_201_CREATED)
def api_create_bug(
    project_id: str,
    body: BugCreate,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    bug = create_bug(
        session,
        project_id,
        title=body.title,
        description=body.description,
        preconditions=body.preconditions,
        steps=body.steps,
        expected=body.expected,
        actual=body.actual,
        environment_label=body.environment_label,
        build_label=body.build_label,
        severity=body.severity.value,
        severity_rationale=body.severity_rationale,
        priority=body.priority.value,
        priority_rationale=body.priority_rationale,
        reproducibility=body.reproducibility.value,
        suspected_cause=body.suspected_cause,
        module_id=body.module_id,
        related_case_id=body.related_case_id,
    )
    similar = find_similar_bugs(session, project_id, bug.title, exclude_bug_id=bug.id)
    return _envelope(serialize_bug(bug), request, {"similar_bugs": similar})


@router.get("/projects/{project_id}/bugs/{bug_id}")
def api_get_bug(
    project_id: str,
    bug_id: str,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    bug = get_scoped_or_404(session, Bug, project_id, bug_id, "Bug")
    similar = find_similar_bugs(session, project_id, bug.title, exclude_bug_id=bug.id)
    return _envelope(serialize_bug(bug), request, {"similar_bugs": similar})


@router.patch("/projects/{project_id}/bugs/{bug_id}")
def api_update_bug(
    project_id: str,
    bug_id: str,
    body: BugUpdate,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    bug = update_bug(
        session,
        project_id,
        bug_id,
        expected_version=body.expected_version,
        title=body.title,
        description=body.description,
        preconditions=body.preconditions,
        steps=body.steps,
        expected=body.expected,
        actual=body.actual,
        environment_label=body.environment_label,
        build_label=body.build_label,
        severity=body.severity.value if body.severity else None,
        severity_rationale=body.severity_rationale,
        priority=body.priority.value if body.priority else None,
        priority_rationale=body.priority_rationale,
        reproducibility=body.reproducibility.value if body.reproducibility else None,
        suspected_cause=body.suspected_cause,
        retest_note=body.retest_note,
        module_id=body.module_id,
    )
    return _envelope(serialize_bug(bug), request)


@router.post("/projects/{project_id}/bugs/{bug_id}/transition")
def api_transition_bug(
    project_id: str,
    bug_id: str,
    body: BugTransitionRequest,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    bug = transition_bug(
        session,
        project_id,
        bug_id,
        expected_version=body.expected_version,
        to_status=body.to_status,
        note=body.note,
    )
    return _envelope(serialize_bug(bug), request)


# ---- AI Job Submission ----


@router.post("/projects/{project_id}/ai/analyze", status_code=status.HTTP_202_ACCEPTED)
def api_ai_analyze(
    project_id: str,
    body: AnalyzeRequest,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    get_project_or_404(session, project_id)
    if not body.source_ids and not body.revision_ids:
        raise ValidationError("Provide at least one source_id or revision_id to analyze.")
    job = _submit_job(
        session,
        settings,
        request,
        project_id=project_id,
        kind=JobKind.ANALYZE.value,
        input_ref={
            **body.model_dump(),
            "model": body.model or _get_effective_model(session, settings, task="draft_bug"),
        },
        idempotency_key=idempotency_key,
    )
    return _envelope({"job_id": job.id, "state": job.state}, request)


@router.post("/projects/{project_id}/ai/test-cases", status_code=status.HTTP_202_ACCEPTED)
def api_ai_generate_cases(
    project_id: str,
    body: GenerateCasesRequest,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    get_project_or_404(session, project_id)
    job = _submit_job(
        session,
        settings,
        request,
        project_id=project_id,
        kind=JobKind.GENERATE_CASES.value,
        input_ref={
            "requirement_revision_ids": body.requirement_revision_ids,
            "types": [t.value for t in body.types],
            "max_cases": body.max_cases,
            "instructions": body.instructions,
            "model": body.model or _get_effective_model(session, settings),
        },
        idempotency_key=idempotency_key,
    )
    return _envelope({"job_id": job.id, "state": job.state}, request)


@router.post("/projects/{project_id}/ai/bug-draft", status_code=status.HTTP_202_ACCEPTED)
def api_ai_bug_draft(
    project_id: str,
    body: DraftBugAIRequest,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    get_project_or_404(session, project_id)
    job = _submit_job(
        session,
        settings,
        request,
        project_id=project_id,
        kind=JobKind.DRAFT_BUG.value,
        input_ref={
            **body.model_dump(),
            "model": body.model or _get_effective_model(session, settings, task="draft_bug"),
        },
        idempotency_key=idempotency_key,
    )
    return _envelope({"job_id": job.id, "state": job.state}, request)


# ---- Agent Mentor Chat (read-only) ----


@router.get("/projects/{project_id}/chats")
def api_list_chats(
    project_id: str,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    get_project_or_404(session, project_id)
    chats = list(
        session.execute(
            select(ChatSession)
            .where(ChatSession.project_id == project_id)
            .order_by(ChatSession.updated_at.desc())
        )
        .scalars()
        .all()
    )
    return _envelope(
        [{"id": c.id, "title": c.title, "created_at": c.created_at.isoformat()} for c in chats],
        request,
    )


@router.post("/projects/{project_id}/chats", status_code=status.HTTP_201_CREATED)
def api_create_chat(
    project_id: str,
    body: ChatSessionCreate,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    get_project_or_404(session, project_id)
    chat = ChatSession(project_id=project_id, title=body.title.strip() or "Testing Mentor Chat")
    session.add(chat)
    session.commit()
    session.refresh(chat)
    return _envelope({"id": chat.id, "title": chat.title}, request)


@router.get("/projects/{project_id}/chats/{session_id}/messages")
def api_list_chat_messages(
    project_id: str,
    session_id: str,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    get_scoped_or_404(session, ChatSession, project_id, session_id, "Chat session")
    msgs = list(
        session.execute(
            select(ChatMessage)
            .where(ChatMessage.project_id == project_id, ChatMessage.session_id == session_id)
            .order_by(ChatMessage.created_at.asc())
        )
        .scalars()
        .all()
    )
    return _envelope(
        [
            {
                "id": m.id,
                "role": m.role,
                "content": m.redacted_content,
                "source_refs": m.source_refs_json,
                "assumptions": m.assumptions_json,
                "metadata": m.metadata_json,
                "created_at": m.created_at.isoformat(),
            }
            for m in msgs
        ],
        request,
    )


@router.post(
    "/projects/{project_id}/chats/{session_id}/messages", status_code=status.HTTP_202_ACCEPTED
)
def api_send_chat_message(
    project_id: str,
    session_id: str,
    body: ChatMessageCreate,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    get_scoped_or_404(session, ChatSession, project_id, session_id, "Chat session")
    user_msg = ChatMessage(
        project_id=project_id,
        session_id=session_id,
        role="user",
        redacted_content=redact_text(body.question.strip()),
    )
    session.add(user_msg)
    session.commit()
    job = _submit_job(
        session,
        settings,
        request,
        project_id=project_id,
        kind=JobKind.MENTOR_ANSWER.value,
        input_ref={
            "session_id": session_id,
            "question": body.question.strip(),
            "model": body.model or _get_effective_model(session, settings, task="mentor_answer"),
        },
        idempotency_key=idempotency_key,
    )
    return _envelope({"job_id": job.id, "state": job.state}, request)


# ---- Metrics & Exports ----


@router.get("/projects/{project_id}/metrics")
def api_project_metrics(
    project_id: str,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    return _envelope(get_project_metrics(session, project_id), request)


@router.post("/projects/{project_id}/exports", status_code=status.HTTP_201_CREATED)
def api_create_export(
    project_id: str,
    body: ExportRequest,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    rec = generate_export(
        session,
        settings,
        project_id,
        export_type=body.export_type,
        fmt=body.format,
        scope=body.scope,
        item_ids=body.item_ids,
    )
    return _envelope(
        {
            "id": rec.id,
            "export_type": rec.export_type,
            "format": rec.format,
            "filename": rec.filename,
            "row_count": rec.row_count,
            "sha256": rec.sha256,
            "created_at": rec.created_at.isoformat(),
        },
        request,
    )


@router.get("/projects/{project_id}/exports")
def api_list_exports(
    project_id: str,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    get_project_or_404(session, project_id)
    records = list(
        session.execute(
            select(ExportRecord)
            .where(ExportRecord.project_id == project_id)
            .order_by(ExportRecord.created_at.desc())
            .limit(50)
        )
        .scalars()
        .all()
    )
    return _envelope(
        [
            {
                "id": r.id,
                "export_type": r.export_type,
                "format": r.format,
                "filename": r.filename,
                "row_count": r.row_count,
                "sha256": r.sha256,
                "created_at": r.created_at.isoformat(),
            }
            for r in records
        ],
        request,
    )


@router.get("/projects/{project_id}/exports/{export_id}/content")
def api_download_export(
    project_id: str,
    export_id: str,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    rec = get_scoped_or_404(session, ExportRecord, project_id, export_id, "Export")
    try:
        content = read_bytes_safe(settings.exports_dir, rec.storage_key)
    except FileNotFoundError as exc:
        raise NotFoundError("Export file is no longer present on disk.") from exc
    media_type = (
        "text/csv; charset=utf-8"
        if rec.format == "csv"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{rec.filename}"'},
    )


# ---- Jobs ----


@router.get("/jobs/{job_id}")
def api_get_job(
    job_id: str,
    request: Request,
    project_id: str | None = Query(default=None),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    job = session.get(Job, job_id)
    if job is None or (project_id is not None and job.project_id != project_id):
        raise NotFoundError("Job not found.")
    return _envelope(serialize_job(job), request)


@router.post("/jobs/{job_id}/cancel")
def api_cancel_job(
    job_id: str,
    request: Request,
    project_id: str | None = Query(default=None),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    job = request_cancel_job(session, job_id, project_id=project_id)
    return _envelope(serialize_job(job), request)


# ---- Later-Phase Gated Endpoints (clear 503 responses) ----


@router.post("/projects/{project_id}/automation/runs")
def api_automation_gated(project_id: str) -> dict[str, Any]:
    del project_id
    raise CapabilityUnavailableError(
        "Web/API automation runner is planned for Phase 3 and is disabled in this baseline."
    )


@router.post("/projects/{project_id}/explorations")
def api_explorations_gated(project_id: str) -> dict[str, Any]:
    del project_id
    raise CapabilityUnavailableError(
        "Supervised exploratory testing is planned for Phase 4 and is disabled in this baseline."
    )
