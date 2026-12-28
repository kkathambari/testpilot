"""Shared FastAPI route envelope, model lookup, and job-submission helpers."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.ai.provider import build_provider
from app.api.auth import require_token
from app.config import Settings
from app.db.models import (
    AppSetting,
    Job,
)
from app.jobs.queue import enqueue_job
from app.jobs.worker import execute_job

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


