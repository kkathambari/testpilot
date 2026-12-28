"""Phase 3 FastAPI routes (gated behind ENABLE_UI_CHECKS=true): Text, Layout, Visual, Inputs."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.auth import require_token
from app.config import Settings, get_settings
from app.db.session import get_db
from app.domain.enums import CapabilityUnavailableError
from app.runners.browser import check_playwright_available
from app.services.inspections_service import (
    approve_visual_baseline,
    compare_visual_baseline,
    create_rule_exception,
    delete_rule_exception,
    execute_field_matrix,
    list_rule_exceptions,
    list_visual_baselines,
    preview_field_matrix,
    run_project_ui_scan,
)

inspections_router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_token)])


def _gate(settings: Settings) -> None:
    if not settings.enable_ui_checks:
        raise CapabilityUnavailableError(
            "UI, Text & Input Validation checks (Phase 3) are disabled. "
            "Set ENABLE_UI_CHECKS=true in .env to enable."
        )


def _env(data: Any, request: Request) -> dict[str, Any]:
    return {"data": data, "meta": {"request_id": getattr(request.state, "request_id", "")}}


class UiScanRequest(BaseModel):
    environment_id: str
    url: str = Field(min_length=4, max_length=1000)
    viewports: list[list[int]] = Field(default_factory=lambda: [[1440, 900]])
    allowlisted_terms: list[str] = Field(default_factory=list)
    ignored_patterns: list[str] = Field(default_factory=list)
    preferred_terms: dict[str, str] = Field(default_factory=dict)
    reuse_auth_state: bool = False


class BaselineApproveRequest(BaseModel):
    observation_id: str
    build_label: str = ""
    masks: list[list[int]] = Field(default_factory=list)
    tolerance_percent: float = Field(default=0.5, ge=0.0, le=100.0)


class VisualDiffRequest(BaseModel):
    baseline_id: str
    current_observation_id: str
    tolerance_percent: float | None = Field(default=None, ge=0.0, le=100.0)
    masks: list[list[int]] | None = None


class FieldMatrixPreviewRequest(BaseModel):
    field_name: str = Field(min_length=1, max_length=120)
    input_type: str = "text"
    required: bool | None = None
    min_length: int | None = Field(default=None, ge=0, le=5000)
    max_length: int | None = Field(default=None, ge=1, le=5000)
    min_num: int | None = None
    max_num: int | None = None
    constraint_source: str = "html_attribute"


class FieldMatrixRunRequest(FieldMatrixPreviewRequest):
    environment_id: str
    url: str = Field(min_length=4, max_length=1000)
    field_selector: str = Field(min_length=1, max_length=255)
    allow_submit: bool = False
    reuse_auth_state: bool = False


class RuleExceptionCreateRequest(BaseModel):
    rule_id: str = Field(default="*", min_length=1, max_length=64)
    pattern: str = Field(min_length=1, max_length=255)
    reason: str = ""


@inspections_router.get("/inspections/capability")
def api_inspections_capability(
    request: Request, settings: Settings = Depends(get_settings)
) -> dict[str, Any]:
    pw_ok, pw_msg = check_playwright_available()
    return _env(
        {
            "enabled": settings.enable_ui_checks,
            "playwright_installed": pw_ok,
            "message": pw_msg,
        },
        request,
    )


@inspections_router.post("/projects/{project_id}/inspections/scan")
def api_run_ui_scan(
    project_id: str,
    body: UiScanRequest,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    vp_tuples = [(int(v[0]), int(v[1])) for v in body.viewports if len(v) == 2]
    data = run_project_ui_scan(
        session,
        settings,
        project_id,
        environment_id=body.environment_id,
        url=body.url,
        viewports=vp_tuples or [(1440, 900)],
        allowlisted_terms=body.allowlisted_terms,
        ignored_patterns=body.ignored_patterns,
        preferred_terms=body.preferred_terms,
        reuse_auth_state=body.reuse_auth_state,
    )
    return _env(data, request)


@inspections_router.get("/projects/{project_id}/visual/baselines")
def api_list_baselines(
    project_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    rows = list_visual_baselines(session, project_id)
    return _env(
        [
            {
                "id": b.id,
                "route": b.route,
                "viewport": b.viewport,
                "build_label": b.build_label,
                "screenshot_key": b.screenshot_key,
                "screenshot_sha256": b.screenshot_sha256,
                "masks": b.masks_json,
                "tolerance_percent": float(b.tolerance_percent),
                "approved_at": b.approved_at.isoformat(),
            }
            for b in rows
        ],
        request,
    )


@inspections_router.post(
    "/projects/{project_id}/visual/baselines", status_code=status.HTTP_201_CREATED
)
def api_approve_baseline(
    project_id: str,
    body: BaselineApproveRequest,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    bl = approve_visual_baseline(
        session,
        settings,
        project_id,
        observation_id=body.observation_id,
        build_label=body.build_label,
        masks=body.masks,
        tolerance_percent=body.tolerance_percent,
    )
    return _env(
        {
            "id": bl.id,
            "route": bl.route,
            "viewport": bl.viewport,
            "build_label": bl.build_label,
            "screenshot_key": bl.screenshot_key,
            "tolerance_percent": float(bl.tolerance_percent),
            "masks": bl.masks_json,
        },
        request,
    )


@inspections_router.post("/projects/{project_id}/visual/diffs")
def api_compare_visual(
    project_id: str,
    body: VisualDiffRequest,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    res = compare_visual_baseline(
        session,
        settings,
        project_id,
        baseline_id=body.baseline_id,
        current_observation_id=body.current_observation_id,
        tolerance_percent=body.tolerance_percent,
        masks=body.masks,
    )
    return _env(res, request)


@inspections_router.post("/projects/{project_id}/fields/matrix")
def api_preview_field_matrix(
    project_id: str,
    body: FieldMatrixPreviewRequest,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    cases = preview_field_matrix(
        session,
        project_id,
        field_name=body.field_name,
        input_type=body.input_type,
        required=body.required,
        min_length=body.min_length,
        max_length=body.max_length,
        min_num=body.min_num,
        max_num=body.max_num,
        constraint_source=body.constraint_source,
    )
    return _env({"cases": cases}, request)


@inspections_router.post("/projects/{project_id}/fields/run")
def api_run_field_matrix(
    project_id: str,
    body: FieldMatrixRunRequest,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    data = execute_field_matrix(
        session,
        settings,
        project_id,
        environment_id=body.environment_id,
        url=body.url,
        field_selector=body.field_selector,
        field_name=body.field_name,
        input_type=body.input_type,
        required=body.required,
        min_length=body.min_length,
        max_length=body.max_length,
        min_num=body.min_num,
        max_num=body.max_num,
        constraint_source=body.constraint_source,
        allow_submit=body.allow_submit,
        reuse_auth_state=body.reuse_auth_state,
    )
    return _env(data, request)


@inspections_router.get("/projects/{project_id}/inspections/exceptions")
def api_list_exceptions(
    project_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    rows = list_rule_exceptions(session, project_id)
    return _env(
        [
            {
                "id": e.id,
                "rule_id": e.rule_id,
                "pattern": e.pattern,
                "reason": e.reason,
                "created_at": e.created_at.isoformat(),
            }
            for e in rows
        ],
        request,
    )


@inspections_router.post(
    "/projects/{project_id}/inspections/exceptions", status_code=status.HTTP_201_CREATED
)
def api_create_exception(
    project_id: str,
    body: RuleExceptionCreateRequest,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    e = create_rule_exception(
        session,
        project_id,
        rule_id=body.rule_id,
        pattern=body.pattern,
        reason=body.reason,
    )
    return _env(
        {"id": e.id, "rule_id": e.rule_id, "pattern": e.pattern, "reason": e.reason},
        request,
    )


@inspections_router.delete(
    "/projects/{project_id}/inspections/exceptions/{exception_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def api_delete_exception(
    project_id: str,
    exception_id: str,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    _gate(settings)
    delete_rule_exception(session, project_id, exception_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
