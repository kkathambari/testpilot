"""AI job submission, mentor chat, metrics, exports, jobs, and gated endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, Query, Request, status
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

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
from app.jobs.queue import request_cancel_job, serialize_job
from app.policy.redaction import redact_text
from app.services.exports import generate_export
from app.services.projects import (
    get_project_metrics,
)

router = APIRouter()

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
