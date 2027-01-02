"""AI job submission, mentor chat, metrics, exports, jobs, and gated endpoints."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, Query, Request, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.consistency import check_case_consistency
from app.ai.test_design import (
    generate_decision_table,
    generate_deterministic_cases,
    generate_pairwise_matrix,
)
from app.api.routes.common import _envelope, _get_effective_model, _submit_job
from app.api.schemas import (
    AnalyzeRequest,
    ChatMessageCreate,
    ChatSessionCreate,
    DraftBugAIRequest,
    ExportRequest,
    GenerateCasesRequest,
)
from app.config import Settings, get_settings
from app.db.models import (
    ChatMessage,
    ChatSession,
    ExportRecord,
    Job,
    Requirement,
    RequirementRevision,
)
from app.db.repositories import get_project_or_404, get_scoped_or_404
from app.db.session import get_db
from app.domain.enums import (
    CapabilityUnavailableError,
    JobKind,
    NotFoundError,
    ValidationError,
)
from app.evidence.storage import read_bytes_safe
from app.jobs.queue import request_cancel_job, requeue_job_bounded, serialize_job
from app.jobs.worker import DEFAULT_MAX_JOB_RETRIES, RETRYABLE_ERROR_CODES
from app.policy.redaction import redact_text
from app.services.cases import create_case
from app.services.exports import generate_export
from app.services.projects import (
    get_project_metrics,
)

router = APIRouter()

# ---- AI Job Submission ----


class DesignGenerateRequest(BaseModel):
    requirement_revision_ids: list[str] = Field(min_length=1, max_length=20)
    mode: Literal["deterministic", "ollama", "hybrid"] = "deterministic"
    max_cases_per_req: int = Field(default=6, ge=1, le=12)
    types: list[str] = Field(default_factory=lambda: ["positive", "negative", "boundary"])
    instructions: str = ""
    decision_conditions: list[str] = Field(default_factory=list)
    pairwise_dimensions: dict[str, list[str]] = Field(default_factory=dict)
    save_as_drafts: bool = False


class DesignDraftItem(BaseModel):
    title: str = Field(min_length=3, max_length=255)
    case_type: str = "positive"
    priority: str = "P2"
    preconditions: list[str] = Field(default_factory=list)
    steps: list[dict[str, Any]] = Field(min_length=1)
    expected_summary: str = ""
    requirement_revision_ids: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)
    test_technique: str = "deterministic"
    confidence: str = "deterministic_high"
    provenance_source: str = "deterministic"
    test_objective: str = ""
    confirmed_facts: list[str] = Field(default_factory=list)
    confirm_duplicate: bool = False


class DesignSaveDraftsRequest(BaseModel):
    cases: list[DesignDraftItem] = Field(min_length=1, max_length=50)


@router.post("/projects/{project_id}/design/generate")
def api_design_generate(
    project_id: str,
    body: DesignGenerateRequest,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Generate test cases in deterministic (default), ollama, or hybrid mode."""
    get_project_or_404(session, project_id)
    req_revs: list[tuple[Requirement, RequirementRevision]] = []
    for rev_id in body.requirement_revision_ids:
        rev = get_scoped_or_404(
            session, RequirementRevision, project_id, rev_id, "Requirement revision"
        )
        req = get_scoped_or_404(session, Requirement, project_id, rev.requirement_id, "Requirement")
        req_revs.append((req, rev))

    preview_cases: list[dict[str, Any]] = []
    decision_tables: list[dict[str, Any]] = []
    if body.mode in {"deterministic", "hybrid"}:
        for req, rev in req_revs:
            designed = generate_deterministic_cases(
                req_id=req.display_id,
                title=req.title,
                text=rev.content,
                max_cases=body.max_cases_per_req,
            )
            for item in designed:
                d = item.to_dict()
                rep = check_case_consistency(
                    d, requirement_id=req.display_id, requirement_text=rev.content
                )
                d["requirement_revision_id"] = rev.id
                d["consistency_status"] = rep.status
                d["consistency_issues"] = [
                    {
                        "code": iss.code,
                        "severity": iss.severity,
                        "requirement_id": iss.requirement_id,
                        "conflicting_requirement": iss.conflicting_requirement,
                        "generated_expected": iss.generated_expected,
                        "message": iss.message,
                    }
                    for iss in rep.issues
                ]
                preview_cases.append(d)
            if body.decision_conditions:
                decision_tables.extend(
                    generate_decision_table(req.display_id, req.title, body.decision_conditions)
                )

    pairwise_rows = (
        generate_pairwise_matrix(body.pairwise_dimensions) if body.pairwise_dimensions else []
    )

    saved_ids: list[str] = []
    if body.save_as_drafts and preview_cases:
        for pc in preview_cases:
            tc, _rev, _dups = create_case(
                session,
                project_id,
                title=pc["title"],
                case_type=pc["type"],
                priority=pc["priority"],
                preconditions=pc["preconditions"],
                steps=pc["steps"],
                expected_summary=pc["expected_summary"],
                requirement_revision_ids=[pc["requirement_revision_id"]],
                assumptions=pc["assumptions"],
                questions=pc["unanswered_questions"],
                provenance={
                    "origin": "deterministic",
                    "test_technique": pc["test_technique"],
                    "test_objective": pc["test_objective"],
                    "confirmed_facts": pc["confirmed_facts"],
                    "confidence": pc["confidence"],
                    "consistency_status": pc["consistency_status"],
                    "consistency_issues": pc["consistency_issues"],
                    "ai_generated": False,
                },
                confirm_duplicate=True,
                as_draft=True,
            )
            saved_ids.append(tc.display_id)

    queued_job_id: str | None = None
    ai_note = ""
    if body.mode in {"ollama", "hybrid"}:
        if settings.ai_provider == "disabled":
            ai_note = (
                "Ollama enrichment skipped because AI_PROVIDER=disabled. "
                "Deterministic drafts remain fully usable offline."
            )
        else:
            job = _submit_job(
                session,
                settings,
                request,
                project_id=project_id,
                kind=JobKind.GENERATE_CASES.value,
                input_ref={
                    "requirement_revision_ids": body.requirement_revision_ids,
                    "types": body.types,
                    "max_cases": min(10, body.max_cases_per_req),
                    "instructions": body.instructions,
                    "model": _get_effective_model(session, settings),
                },
                idempotency_key=idempotency_key,
            )
            queued_job_id = job.id

    return _envelope(
        {
            "mode": body.mode,
            "ai_provider": settings.ai_provider,
            "ai_note": ai_note,
            "preview_cases": preview_cases,
            "decision_tables": decision_tables,
            "pairwise_matrix": pairwise_rows,
            "saved_draft_display_ids": saved_ids,
            "queued_job_id": queued_job_id,
        },
        request,
    )


@router.post("/projects/{project_id}/design/save-drafts", status_code=status.HTTP_201_CREATED)
def api_design_save_drafts(
    project_id: str,
    body: DesignSaveDraftsRequest,
    request: Request,
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    """Persist user-reviewed/edited deterministic preview cases into draft TestCase records."""
    get_project_or_404(session, project_id)
    saved: list[dict[str, Any]] = []
    for item in body.cases:
        tc, _rev, dups = create_case(
            session,
            project_id,
            title=item.title,
            case_type=item.case_type,
            priority=item.priority,
            preconditions=item.preconditions,
            steps=item.steps,
            expected_summary=item.expected_summary,
            requirement_revision_ids=item.requirement_revision_ids or None,
            assumptions=item.assumptions,
            questions=item.questions,
            provenance={
                "origin": item.provenance_source,
                "test_technique": item.test_technique,
                "test_objective": item.test_objective,
                "confirmed_facts": item.confirmed_facts,
                "confidence": item.confidence,
                "ai_generated": item.provenance_source != "deterministic",
            },
            confirm_duplicate=item.confirm_duplicate,
            as_draft=True,
        )
        saved.append({"id": tc.id, "display_id": tc.display_id, "duplicate_warnings": len(dups)})
    return _envelope({"saved": saved, "count": len(saved)}, request)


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


@router.post("/jobs/{job_id}/retry")
def api_retry_job(
    job_id: str,
    request: Request,
    project_id: str | None = Query(default=None),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    """Bounded retry for transient failed/interrupted jobs only (never permanent config errors)."""
    job = session.get(Job, job_id)
    if job is None or (project_id is not None and job.project_id != project_id):
        raise NotFoundError("Job not found.")
    if job.error_code and job.error_code not in RETRYABLE_ERROR_CODES:
        raise ValidationError(
            f"Job failure '{job.error_code}' is non-retryable and must be fixed before running again."
        )
    updated = requeue_job_bounded(
        session, job_id, project_id=project_id, max_retries=DEFAULT_MAX_JOB_RETRIES
    )
    return _envelope(serialize_job(updated), request)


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
