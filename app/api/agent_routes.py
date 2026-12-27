"""Phase 6 FastAPI routes (gated behind ENABLE_AGENT=true): Supervised Testing Agent."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.auth import require_token
from app.config import Settings, get_settings
from app.db.models import AgentTask
from app.db.session import get_db
from app.domain.enums import CapabilityUnavailableError
from app.services.agent_service import (
    ALLOWED_AGENT_TOOLS,
    MAX_AGENT_STEPS,
    approve_agent_task,
    cancel_agent_task,
    create_agent_task_and_plan,
    execute_agent_task,
    export_agent_plan_review_artifact,
    get_agent_audit_events,
    get_regression_recommendations,
    list_agent_tasks,
)

agent_router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_token)])


def _gate(settings: Settings) -> None:
    if not settings.enable_agent:
        raise CapabilityUnavailableError(
            "Supervised Testing Agent (Phase 6) is disabled. Set ENABLE_AGENT=true in .env to enable."
        )


def _env(data: Any, request: Request) -> dict[str, Any]:
    return {"data": data, "meta": {"request_id": getattr(request.state, "request_id", "")}}


def _ser_task(t: AgentTask) -> dict[str, Any]:
    return {
        "id": t.id,
        "display_id": t.display_id,
        "environment_id": t.environment_id,
        "build_id": t.build_id,
        "prompt_text": t.prompt_text,
        "intent": t.intent_json,
        "state": t.state,
        "plan": t.plan_json,
        "plan_hash": t.plan_hash,
        "unresolved_questions": t.unresolved_questions_json,
        "execution_log": t.execution_log_json,
        "summary": t.summary_json,
        "version": t.version,
        "created_at": t.created_at.isoformat(),
    }


class AgentTaskCreateBody(BaseModel):
    prompt_text: str = Field(min_length=3, max_length=2000)
    environment_id: str | None = None
    build_id: str | None = None
    target_url: str | None = None
    api_path: str | None = None
    proposed_steps: list[dict[str, Any]] | None = None


class AgentApproveBody(BaseModel):
    expected_plan_hash: str = Field(min_length=16, max_length=64)


@agent_router.get("/agent/capability")
def api_agent_capability(
    request: Request, settings: Settings = Depends(get_settings)
) -> dict[str, Any]:
    return _env(
        {
            "enabled": settings.enable_agent,
            "max_steps": MAX_AGENT_STEPS,
            "allowed_tools": sorted(ALLOWED_AGENT_TOOLS),
        },
        request,
    )


@agent_router.get("/projects/{project_id}/agent/tasks")
def api_list_agent_tasks(
    project_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    return _env([_ser_task(t) for t in list_agent_tasks(session, project_id)], request)


@agent_router.post(
    "/projects/{project_id}/agent/tasks", status_code=status.HTTP_201_CREATED
)
def api_create_agent_task(
    project_id: str,
    body: AgentTaskCreateBody,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    task = create_agent_task_and_plan(
        session,
        project_id,
        prompt_text=body.prompt_text,
        environment_id=body.environment_id,
        build_id=body.build_id,
        target_url=body.target_url,
        api_path=body.api_path,
        proposed_steps=body.proposed_steps,
    )
    return _env(_ser_task(task), request)


@agent_router.post("/projects/{project_id}/agent/tasks/{task_id}/approve")
def api_approve_agent_task(
    project_id: str,
    task_id: str,
    body: AgentApproveBody,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    task = approve_agent_task(
        session, settings, project_id, task_id, expected_plan_hash=body.expected_plan_hash
    )
    return _env(_ser_task(task), request)


@agent_router.post("/projects/{project_id}/agent/tasks/{task_id}/execute")
def api_execute_agent_task(
    project_id: str,
    task_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    task = execute_agent_task(session, settings, project_id, task_id)
    return _env(_ser_task(task), request)


@agent_router.post("/projects/{project_id}/agent/tasks/{task_id}/cancel")
def api_cancel_agent_task(
    project_id: str,
    task_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    return _env(_ser_task(cancel_agent_task(session, project_id, task_id)), request)


@agent_router.get("/projects/{project_id}/agent/tasks/{task_id}/audit")
def api_agent_task_audit(
    project_id: str,
    task_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    rows = get_agent_audit_events(session, project_id, task_id)
    return _env(
        [
            {
                "id": ev.id,
                "event_type": ev.event_type,
                "tool_name": ev.tool_name,
                "status": ev.status,
                "details": ev.details_json,
                "created_at": ev.created_at.isoformat(),
            }
            for ev in rows
        ],
        request,
    )


@agent_router.get("/projects/{project_id}/agent/tasks/{task_id}/export-plan")
def api_agent_export_plan(
    project_id: str,
    task_id: str,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    _gate(settings)
    code = export_agent_plan_review_artifact(session, project_id, task_id)
    return Response(content=code, media_type="text/x-python; charset=utf-8")


@agent_router.get("/projects/{project_id}/regression/recommendations")
def api_regression_recommendations(
    project_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    return _env(get_regression_recommendations(session, project_id), request)
