"""Phase 2 FastAPI routes (gated behind ENABLE_BROWSER=true): Inspector, Workflows, Findings."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import require_token
from app.config import Settings, get_settings
from app.db.models import (
    BrowserSession,
    Finding,
    Observation,
    Requirement,
    TestCase,
    Workflow,
    WorkflowRevision,
    WorkflowRun,
    WorkflowRunStep,
)
from app.db.repositories import get_project_or_404, record_audit_event
from app.db.session import get_db
from app.domain.enums import CapabilityUnavailableError, NotFoundError
from app.domain.outcomes import (
    OUTCOME_DESCRIPTIONS,
    is_product_defect_outcome,
    normalize_outcome,
)
from app.evidence.storage import read_bytes_safe, secure_delete_file, write_bytes_atomic
from app.inspections.taxonomy import (
    classify_rule_to_category,
    normalize_confidence,
    normalize_severity,
)
from app.runners.browser import check_playwright_available
from app.runners.screenshot_privacy import (
    apply_manual_masks,
    estimate_sensitive_evidence_warnings,
)
from app.services.browser_service import (
    approve_workflow_revision,
    capture_live_session_page,
    capture_session_checkpoint,
    clear_env_auth_state,
    create_workflow,
    discover_project_forms,
    execute_approved_workflow,
    export_workflow_script,
    field_check_live_session_page,
    get_env_auth_state_metadata,
    get_live_session_status,
    navigate_live_session,
    review_finding,
    revise_workflow,
    save_session_auth_state,
    scan_live_session_page,
    start_browser_session,
    stop_browser_session,
)
from app.services.site_crawl_service import run_supervised_site_crawl

browser_router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_token)])


def _env_gate(settings: Settings) -> None:
    if not settings.enable_browser:
        raise CapabilityUnavailableError(
            "Website Testing Engine (Phase 2) is disabled. Set ENABLE_BROWSER=true in .env after installing Playwright Chromium."
        )


def _env(data: Any, request: Request) -> dict[str, Any]:
    return {"data": data, "meta": {"request_id": getattr(request.state, "request_id", "")}}


class SessionStartRequest(BaseModel):
    environment_id: str
    build_id: str | None = None
    mode: str = "guided_headed"
    viewport_width: int = Field(default=1440, ge=320, le=2560)
    viewport_height: int = Field(default=900, ge=320, le=2560)
    scope_confirmed: bool = False
    approval_note: str = ""
    launch_live: bool = False
    headless: bool = True
    start_url: str | None = None
    idle_timeout_seconds: int = Field(default=900, ge=60, le=3600)
    reuse_auth_state: bool = False


class LiveNavigateRequest(BaseModel):
    url: str = Field(min_length=4, max_length=1000)


class LiveFieldCheckRequest(BaseModel):
    field_selector: str = Field(min_length=1, max_length=255)
    field_name: str = Field(min_length=1, max_length=120)
    input_type: str = "text"
    required: bool | None = None
    min_length: int | None = Field(default=None, ge=0, le=5000)
    max_length: int | None = Field(default=None, ge=1, le=5000)
    min_num: int | None = None
    max_num: int | None = None


class CaptureRequest(BaseModel):
    url: str = Field(min_length=4, max_length=1000)
    headless: bool = True
    reuse_auth_state: bool = False


class SiteCrawlRequest(BaseModel):
    environment_id: str
    session_id: str | None = None
    start_url: str | None = None
    max_pages: int = Field(default=8, ge=1, le=20)
    viewport_width: int = Field(default=1440, ge=320, le=2560)
    viewport_height: int = Field(default=900, ge=320, le=2560)
    reuse_auth_state: bool = True
    scope_confirmed: bool = False


class DiscoverFormsRequest(BaseModel):
    environment_id: str
    url: str = Field(min_length=4, max_length=1000)
    reuse_auth_state: bool = False


class WorkflowCreateRequest(BaseModel):
    title: str = Field(min_length=2, max_length=255)
    plan: dict[str, Any]
    case_id: str | None = None
    requirement_id: str | None = None
    unresolved_questions: list[str] = Field(default_factory=list)


class WorkflowReviseRequest(BaseModel):
    expected_version: int = Field(ge=1)
    title: str | None = None
    plan: dict[str, Any]
    case_id: str | None = None
    requirement_id: str | None = None
    unresolved_questions: list[str] = Field(default_factory=list)


class WorkflowApproveRequest(BaseModel):
    environment_id: str
    build_id: str | None = None
    allow_mutations: bool = False


class WorkflowExecuteRequest(BaseModel):
    approval_id: str
    headless: bool = True
    reuse_auth_state: bool = False


class FindingReviewRequest(BaseModel):
    expected_version: int = Field(ge=1)
    status: str
    review_note: str = ""


@browser_router.get("/browser/capability")
def api_browser_capability(
    request: Request, settings: Settings = Depends(get_settings)
) -> dict[str, Any]:
    pw_ok, pw_msg = check_playwright_available()
    return _env(
        {
            "enabled": settings.enable_browser,
            "playwright_installed": pw_ok,
            "message": pw_msg,
        },
        request,
    )


@browser_router.get("/projects/{project_id}/browser/sessions")
def api_list_sessions(
    project_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _env_gate(settings)
    get_project_or_404(session, project_id)
    rows = list(
        session.execute(
            select(BrowserSession)
            .where(BrowserSession.project_id == project_id)
            .order_by(BrowserSession.started_at.desc())
            .limit(30)
        )
        .scalars()
        .all()
    )
    return _env(
        [
            {
                "id": b.id,
                "environment_id": b.environment_id,
                "build_id": b.build_id,
                "mode": b.mode,
                "state": b.state,
                "scope_origin": b.scope_origin,
                "current_url": b.current_url,
                "page_title": b.page_title,
                "viewport": f"{b.viewport_width}x{b.viewport_height}",
                "started_at": b.started_at.isoformat(),
                "ended_at": b.ended_at.isoformat() if b.ended_at else None,
            }
            for b in rows
        ],
        request,
    )


@browser_router.post("/projects/{project_id}/browser/sessions", status_code=status.HTTP_201_CREATED)
def api_start_session(
    project_id: str,
    body: SessionStartRequest,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _env_gate(settings)
    bs = start_browser_session(
        session,
        project_id,
        environment_id=body.environment_id,
        build_id=body.build_id,
        mode=body.mode,
        viewport_width=body.viewport_width,
        viewport_height=body.viewport_height,
        scope_confirmed=body.scope_confirmed,
        approval_note=body.approval_note,
        launch_live=body.launch_live,
        headless=body.headless,
        start_url=body.start_url,
        idle_timeout_seconds=body.idle_timeout_seconds,
        reuse_auth_state=body.reuse_auth_state,
    )
    return _env(
        {
            "id": bs.id,
            "state": bs.state,
            "scope_origin": bs.scope_origin,
            "viewport": f"{bs.viewport_width}x{bs.viewport_height}",
            "launch_live": body.launch_live,
            "route": bs.current_url,
            "title": bs.page_title,
        },
        request,
    )


@browser_router.get("/projects/{project_id}/browser/sessions/{session_id}/status")
def api_live_session_status(
    project_id: str,
    session_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _env_gate(settings)
    return _env(get_live_session_status(session, project_id, session_id), request)


@browser_router.post("/projects/{project_id}/browser/sessions/{session_id}/navigate")
def api_live_session_navigate(
    project_id: str,
    session_id: str,
    body: LiveNavigateRequest,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _env_gate(settings)
    return _env(navigate_live_session(session, project_id, session_id, url=body.url), request)


@browser_router.post("/projects/{project_id}/browser/sessions/{session_id}/capture-current")
def api_live_capture_current(
    project_id: str,
    session_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _env_gate(settings)
    return _env(capture_live_session_page(session, settings, project_id, session_id), request)


@browser_router.post("/projects/{project_id}/browser/sessions/{session_id}/scan-current")
def api_live_scan_current(
    project_id: str,
    session_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _env_gate(settings)
    return _env(scan_live_session_page(session, settings, project_id, session_id), request)


@browser_router.post("/projects/{project_id}/browser/sessions/{session_id}/field-check")
def api_live_field_check(
    project_id: str,
    session_id: str,
    body: LiveFieldCheckRequest,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _env_gate(settings)
    return _env(
        field_check_live_session_page(
            session,
            project_id,
            session_id,
            field_selector=body.field_selector,
            field_name=body.field_name,
            input_type=body.input_type,
            required=body.required,
            min_length=body.min_length,
            max_length=body.max_length,
            min_num=body.min_num,
            max_num=body.max_num,
        ),
        request,
    )


@browser_router.post("/projects/{project_id}/browser/sessions/{session_id}/capture")
def api_capture_checkpoint(
    project_id: str,
    session_id: str,
    body: CaptureRequest,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _env_gate(settings)
    data = capture_session_checkpoint(
        session,
        settings,
        project_id,
        session_id,
        url=body.url,
        headless=body.headless,
        reuse_auth_state=body.reuse_auth_state,
    )
    return _env(data, request)


@browser_router.post("/projects/{project_id}/browser/sessions/{session_id}/auth-state/save")
def api_save_session_auth_state(
    project_id: str,
    session_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _env_gate(settings)
    return _env(save_session_auth_state(session, settings, project_id, session_id), request)


@browser_router.get("/projects/{project_id}/browser/environments/{env_id}/auth-state")
def api_get_env_auth_state(
    project_id: str,
    env_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _env_gate(settings)
    return _env(get_env_auth_state_metadata(session, project_id, env_id), request)


@browser_router.delete("/projects/{project_id}/browser/environments/{env_id}/auth-state")
def api_clear_env_auth_state(
    project_id: str,
    env_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _env_gate(settings)
    return _env(clear_env_auth_state(session, project_id, env_id), request)


@browser_router.post("/projects/{project_id}/browser/crawl")
def api_supervised_site_crawl(
    project_id: str,
    body: SiteCrawlRequest,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _env_gate(settings)
    return _env(
        run_supervised_site_crawl(
            session,
            settings,
            project_id,
            environment_id=body.environment_id,
            session_id=body.session_id,
            start_url=body.start_url,
            max_pages=body.max_pages,
            viewport_width=body.viewport_width,
            viewport_height=body.viewport_height,
            reuse_auth_state=body.reuse_auth_state,
            scope_confirmed=body.scope_confirmed,
        ),
        request,
    )


@browser_router.post("/projects/{project_id}/browser/sessions/{session_id}/stop")
def api_stop_session(
    project_id: str,
    session_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _env_gate(settings)
    bs = stop_browser_session(session, project_id, session_id)
    return _env({"id": bs.id, "state": bs.state}, request)


@browser_router.post("/projects/{project_id}/browser/discover-forms")
def api_discover_forms(
    project_id: str,
    body: DiscoverFormsRequest,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _env_gate(settings)
    data = discover_project_forms(
        session,
        settings,
        project_id,
        environment_id=body.environment_id,
        url=body.url,
        reuse_auth_state=body.reuse_auth_state,
    )
    return _env(data, request)


@browser_router.get("/projects/{project_id}/workflows")
def api_list_workflows(
    project_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _env_gate(settings)
    get_project_or_404(session, project_id)
    wfs = list(
        session.execute(
            select(Workflow)
            .where(Workflow.project_id == project_id, Workflow.archived_at.is_(None))
            .order_by(Workflow.updated_at.desc())
        )
        .scalars()
        .all()
    )
    req_display = {
        r.id: r.display_id
        for r in session.execute(select(Requirement).where(Requirement.project_id == project_id))
        .scalars()
        .all()
    }
    case_display = {
        c.id: c.display_id
        for c in session.execute(select(TestCase).where(TestCase.project_id == project_id))
        .scalars()
        .all()
    }
    items = []
    for wf in wfs:
        rev = (
            session.get(WorkflowRevision, wf.current_revision_id)
            if wf.current_revision_id
            else None
        )
        rev_ids = list(
            session.execute(
                select(WorkflowRevision.id).where(WorkflowRevision.workflow_id == wf.id)
            )
            .scalars()
            .all()
        )
        run_ids = (
            list(
                session.execute(
                    select(WorkflowRun.id).where(WorkflowRun.workflow_revision_id.in_(rev_ids))
                )
                .scalars()
                .all()
            )
            if rev_ids
            else []
        )
        finding_count = (
            len(
                list(
                    session.execute(select(Finding.id).where(Finding.run_id.in_(run_ids)))
                    .scalars()
                    .all()
                )
            )
            if run_ids
            else 0
        )
        items.append(
            {
                "id": wf.id,
                "display_id": wf.display_id,
                "title": wf.title,
                "version": wf.version,
                "revision_no": rev.revision_no if rev else None,
                "steps": rev.steps_json if rev else [],
                "allow_mutations": rev.allow_mutations if rev else False,
                "unresolved_questions": rev.unresolved_questions_json if rev else [],
                "requirement_id": wf.requirement_id,
                "requirement_display_id": req_display.get(wf.requirement_id or ""),
                "case_id": wf.case_id,
                "case_display_id": case_display.get(wf.case_id or ""),
                "run_count": len(run_ids),
                "finding_count": finding_count,
            }
        )
    return _env(items, request)


@browser_router.post("/projects/{project_id}/workflows", status_code=status.HTTP_201_CREATED)
def api_create_workflow(
    project_id: str,
    body: WorkflowCreateRequest,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _env_gate(settings)
    wf, rev = create_workflow(
        session,
        project_id,
        title=body.title,
        plan_dict=body.plan,
        case_id=body.case_id,
        requirement_id=body.requirement_id,
        unresolved_questions=body.unresolved_questions,
    )
    return _env(
        {
            "id": wf.id,
            "display_id": wf.display_id,
            "title": wf.title,
            "version": wf.version,
            "revision_no": rev.revision_no,
            "steps": rev.steps_json,
            "requirement_id": wf.requirement_id,
            "case_id": wf.case_id,
        },
        request,
    )


@browser_router.patch("/projects/{project_id}/workflows/{workflow_id}")
def api_revise_workflow(
    project_id: str,
    workflow_id: str,
    body: WorkflowReviseRequest,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _env_gate(settings)
    wf, rev = revise_workflow(
        session,
        project_id,
        workflow_id,
        expected_version=body.expected_version,
        title=body.title,
        plan_dict=body.plan,
        case_id=body.case_id,
        requirement_id=body.requirement_id,
        unresolved_questions=body.unresolved_questions,
    )
    return _env(
        {
            "id": wf.id,
            "display_id": wf.display_id,
            "version": wf.version,
            "revision_no": rev.revision_no,
            "requirement_id": wf.requirement_id,
            "case_id": wf.case_id,
        },
        request,
    )


@browser_router.post("/projects/{project_id}/workflows/{workflow_id}/approve")
def api_approve_workflow(
    project_id: str,
    workflow_id: str,
    body: WorkflowApproveRequest,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _env_gate(settings)
    app_rec = approve_workflow_revision(
        session,
        settings,
        project_id,
        workflow_id,
        environment_id=body.environment_id,
        build_id=body.build_id,
        allow_mutations=body.allow_mutations,
    )
    return _env(
        {
            "approval_id": app_rec.id,
            "plan_hash": app_rec.plan_hash,
            "scope_origin": app_rec.scope_origin,
            "expires_at": app_rec.expires_at.isoformat(),
        },
        request,
    )


@browser_router.post("/projects/{project_id}/workflows/{workflow_id}/run")
def api_run_workflow(
    project_id: str,
    workflow_id: str,
    body: WorkflowExecuteRequest,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _env_gate(settings)
    out = execute_approved_workflow(
        session,
        settings,
        project_id,
        workflow_id,
        approval_id=body.approval_id,
        headless=body.headless,
        reuse_auth_state=body.reuse_auth_state,
    )
    return _env(out, request)


@browser_router.get("/projects/{project_id}/workflows/{workflow_id}/export-python")
def api_export_workflow_py(
    project_id: str,
    workflow_id: str,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    _env_gate(settings)
    code = export_workflow_script(session, project_id, workflow_id)
    return Response(content=code, media_type="text/x-python; charset=utf-8")


@browser_router.get("/projects/{project_id}/workflow-runs")
def api_list_workflow_runs(
    project_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _env_gate(settings)
    get_project_or_404(session, project_id)
    runs = list(
        session.execute(
            select(WorkflowRun)
            .where(WorkflowRun.project_id == project_id)
            .order_by(WorkflowRun.created_at.desc())
            .limit(40)
        )
        .scalars()
        .all()
    )
    out = []
    for r in runs:
        steps = list(
            session.execute(
                select(WorkflowRunStep)
                .where(WorkflowRunStep.run_id == r.id)
                .order_by(WorkflowRunStep.step_index.asc())
            )
            .scalars()
            .all()
        )
        out.append(
            {
                "id": r.id,
                "workflow_revision_id": r.workflow_revision_id,
                "state": r.state,
                "outcome": r.outcome,
                "standardized_outcome": normalize_outcome(r.outcome).value,
                "is_product_defect": is_product_defect_outcome(r.outcome),
                "outcome_meaning": OUTCOME_DESCRIPTIONS[normalize_outcome(r.outcome)],
                "summary": r.summary,
                "created_at": r.created_at.isoformat(),
                "steps": [
                    {
                        "step_index": s.step_index,
                        "action": s.action,
                        "status": s.status,
                        "actual": s.actual,
                        "expected": s.expected,
                        "error_category": s.error_category,
                        "duration_ms": s.duration_ms,
                        "screenshot_key": s.screenshot_key,
                    }
                    for s in steps
                ],
            }
        )
    return _env(out, request)


@browser_router.get("/projects/{project_id}/observations")
def api_list_observations(
    project_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _env_gate(settings)
    get_project_or_404(session, project_id)
    rows = list(
        session.execute(
            select(Observation)
            .where(Observation.project_id == project_id)
            .order_by(Observation.created_at.desc())
            .limit(30)
        )
        .scalars()
        .all()
    )
    return _env(
        [
            {
                "id": o.id,
                "source": o.source,
                "route": o.route,
                "viewport": o.viewport,
                "screenshot_key": o.screenshot_key,
                "screenshot_sha256": o.screenshot_sha256,
                "observed_value": o.observed_value_json,
                "created_at": o.created_at.isoformat(),
            }
            for o in rows
        ],
        request,
    )


@browser_router.get("/projects/{project_id}/findings")
def api_list_findings(
    project_id: str,
    request: Request,
    status_filter: str | None = None,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _env_gate(settings)
    get_project_or_404(session, project_id)
    stmt = (
        select(Finding).where(Finding.project_id == project_id).order_by(Finding.created_at.desc())
    )
    if status_filter:
        stmt = stmt.where(Finding.status == status_filter)
    rows = list(session.execute(stmt.limit(100)).scalars().all())
    return _env(
        [
            {
                "id": f.id,
                "display_id": f.display_id,
                "rule_id": f.rule_id,
                "category": f.category,
                "title": f.title,
                "defect_category": classify_rule_to_category(f.rule_id).value,
                "severity": normalize_severity(f.suspected_severity).value,
                "confidence": normalize_confidence(f.confidence_label).value,
                "actual": f.actual,
                "expected": f.expected,
                "expected_source": f.expected_source,
                "status": f.status,
                "suspected_severity": f.suspected_severity,
                "confidence_label": f.confidence_label,
                "review_note": f.review_note,
                "rationale": f.rationale,
                "element_selector": f.element_selector,
                "repro_steps": f.repro_steps_json,
                "evidence_key": f.evidence_key,
                "version": f.version,
                "created_at": f.created_at.isoformat(),
            }
            for f in rows
        ],
        request,
    )


@browser_router.post("/projects/{project_id}/findings/{finding_id}/review")
def api_review_finding(
    project_id: str,
    finding_id: str,
    body: FindingReviewRequest,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _env_gate(settings)
    f = review_finding(
        session,
        project_id,
        finding_id,
        expected_version=body.expected_version,
        status=body.status,
        review_note=body.review_note,
    )
    return _env(
        {"id": f.id, "display_id": f.display_id, "status": f.status, "version": f.version},
        request,
    )


@browser_router.get("/projects/{project_id}/evidence/{storage_key:path}")
def api_download_evidence(
    project_id: str,
    storage_key: str,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    _env_gate(settings)
    if not storage_key.startswith(f"{project_id}/"):
        raise NotFoundError("Evidence not found in this project.")
    obs = session.execute(
        select(Observation).where(
            Observation.project_id == project_id, Observation.screenshot_key == storage_key
        )
    ).scalar_one_or_none()
    step = session.execute(
        select(WorkflowRunStep).where(
            WorkflowRunStep.project_id == project_id, WorkflowRunStep.screenshot_key == storage_key
        )
    ).scalar_one_or_none()
    if obs is None and step is None:
        raise NotFoundError("Evidence record not found.")
    try:
        blob = read_bytes_safe(settings.attachments_dir, storage_key)
    except FileNotFoundError as exc:
        raise NotFoundError("Evidence file missing on disk.") from exc
    return Response(content=blob, media_type="image/png")


class EvidenceMaskRequest(BaseModel):
    regions: list[list[int]] = Field(min_length=1, max_length=20)
    color: str = Field(default="#1f2937", max_length=32)


@browser_router.get("/projects/{project_id}/evidence-privacy/{storage_key:path}")
def api_evidence_privacy_warnings(
    project_id: str,
    storage_key: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _env_gate(settings)
    if not storage_key.startswith(f"{project_id}/"):
        raise NotFoundError("Evidence not found in this project.")
    obs = session.execute(
        select(Observation).where(
            Observation.project_id == project_id, Observation.screenshot_key == storage_key
        )
    ).scalar_one_or_none()
    route = obs.route if obs else ""
    warnings = estimate_sensitive_evidence_warnings(
        url=route,
        masked_count=0,
        mask_enabled=settings.screenshot_mask_sensitive,
        visible_text_sample="",
    )
    return _env(
        {
            "storage_key": storage_key,
            "route": route,
            "warnings": warnings,
            "retention_days": settings.evidence_retention_days,
        },
        request,
    )


@browser_router.post("/projects/{project_id}/evidence-mask/{storage_key:path}")
def api_mask_evidence(
    project_id: str,
    storage_key: str,
    body: EvidenceMaskRequest,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Apply user-specified manual rectangular masks and save a redacted screenshot copy."""
    _env_gate(settings)
    if not storage_key.startswith(f"{project_id}/"):
        raise NotFoundError("Evidence not found in this project.")
    try:
        raw_png = read_bytes_safe(settings.attachments_dir, storage_key)
    except FileNotFoundError as exc:
        raise NotFoundError("Evidence file missing on disk.") from exc
    tuples = [(int(r[0]), int(r[1]), int(r[2]), int(r[3])) for r in body.regions if len(r) == 4]
    masked_png = apply_manual_masks(raw_png, tuples, color=body.color)
    new_key, new_sha = write_bytes_atomic(settings.attachments_dir, project_id, "png", masked_png)

    obs = session.execute(
        select(Observation).where(
            Observation.project_id == project_id, Observation.screenshot_key == storage_key
        )
    ).scalar_one_or_none()
    if obs is not None:
        obs.screenshot_key = new_key
        obs.screenshot_sha256 = new_sha
    for fnd in (
        session.execute(
            select(Finding).where(
                Finding.project_id == project_id, Finding.evidence_key == storage_key
            )
        )
        .scalars()
        .all()
    ):
        fnd.evidence_key = new_key
    record_audit_event(
        session,
        project_id=project_id,
        event_type="evidence_manually_masked",
        object_type="evidence",
        object_id=new_key,
        details={"regions_count": len(tuples), "sha256": new_sha},
    )
    session.commit()
    return _env(
        {"storage_key": new_key, "sha256": new_sha, "regions_masked": len(tuples)},
        request,
    )


@browser_router.delete("/projects/{project_id}/evidence/{storage_key:path}")
def api_delete_evidence(
    project_id: str,
    storage_key: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Best-effort overwrite-then-delete evidence file and unlink DB references."""
    _env_gate(settings)
    if not storage_key.startswith(f"{project_id}/"):
        raise NotFoundError("Evidence not found in this project.")
    deleted = secure_delete_file(settings.attachments_dir, storage_key)
    for obs in (
        session.execute(
            select(Observation).where(
                Observation.project_id == project_id, Observation.screenshot_key == storage_key
            )
        )
        .scalars()
        .all()
    ):
        obs.screenshot_key = ""
        obs.screenshot_sha256 = ""
    for fnd in (
        session.execute(
            select(Finding).where(
                Finding.project_id == project_id, Finding.evidence_key == storage_key
            )
        )
        .scalars()
        .all()
    ):
        fnd.evidence_key = None
    record_audit_event(
        session,
        project_id=project_id,
        event_type="evidence_deleted",
        object_type="evidence",
        object_id=storage_key,
        details={"file_deleted": deleted},
    )
    session.commit()
    return _env(
        {
            "deleted": deleted,
            "storage_key": storage_key,
            "ssd_caveat": (
                "Single-pass overwrite + unlink performed. On SSDs or copy-on-write filesystems, "
                "physical erasure is not guaranteed; enable OS full-disk encryption (BitLocker)."
            ),
        },
        request,
    )
