"""Phase 4 FastAPI routes (gated behind ENABLE_API_LAB=true): API Testing Laboratory."""

from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.auth import require_token
from app.config import Settings, get_settings
from app.db.session import get_db
from app.domain.enums import CapabilityUnavailableError
from app.services.api_lab_service import (
    approve_api_request,
    compare_api_runs,
    create_api_draft_from_observation,
    create_api_request,
    create_collection,
    execute_approved_api_request,
    export_api_run_csv,
    fetch_openapi_spec_from_env,
    import_openapi_spec_static,
    import_postman_collection_static,
    list_api_requests,
    list_api_runs,
    list_collections,
    preview_api_variants,
    revise_api_request,
)

api_lab_router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_token)])


def _gate(settings: Settings) -> None:
    if not settings.enable_api_lab:
        raise CapabilityUnavailableError(
            "API Testing Laboratory (Phase 4) is disabled. Set ENABLE_API_LAB=true in .env to enable."
        )


def _env(data: Any, request: Request) -> dict[str, Any]:
    return {"data": data, "meta": {"request_id": getattr(request.state, "request_id", "")}}


class CollectionCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    notes: str = ""


class PostmanImportPayload(BaseModel):
    collection: dict[str, Any]
    name_override: str = ""
    collection_id: str | None = None
    mode: Literal["create", "sync"] = "create"


class OpenApiImportPayload(BaseModel):
    spec: dict[str, Any]
    name_override: str = ""
    collection_id: str | None = None
    mode: Literal["create", "sync"] = "create"


class OpenApiUrlSyncPayload(BaseModel):
    environment_id: str
    spec_path_or_url: str = Field(min_length=1, max_length=1000)
    name_override: str = ""
    collection_id: str | None = None
    mode: Literal["create", "sync"] = "sync"


class ApiRequestCreateBody(BaseModel):
    collection_id: str | None = None
    name: str = Field(min_length=1, max_length=255)
    method: str = "GET"
    path: str = Field(min_length=1, max_length=1000)
    query: dict[str, str] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    body: Any | None = None
    secret_refs: list[str] = Field(default_factory=list)
    assertions: list[dict[str, Any]] = Field(default_factory=list)
    allow_mutations: bool = False


class ApiRequestReviseBody(ApiRequestCreateBody):
    name: str | None = None  # type: ignore[assignment]
    expected_version: int = Field(ge=1)


class ApiApproveBody(BaseModel):
    environment_id: str
    build_id: str | None = None
    allow_mutations: bool = False


class ApiExecuteBody(BaseModel):
    approval_id: str
    variables: dict[str, str] = Field(default_factory=dict)
    secrets: dict[str, str] = Field(default_factory=dict)


class ApiVariantsBody(BaseModel):
    base_body: dict[str, Any] = Field(default_factory=dict)
    field_contracts: list[dict[str, Any]] = Field(default_factory=list)


class ApiCompareBody(BaseModel):
    baseline_run_id: str
    current_run_id: str


@api_lab_router.get("/api-lab/capability")
def api_lab_capability(
    request: Request, settings: Settings = Depends(get_settings)
) -> dict[str, Any]:
    return _env({"enabled": settings.enable_api_lab, "adapter": "httpx"}, request)


@api_lab_router.get("/projects/{project_id}/api-collections")
def api_list_collections(
    project_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    rows = list_collections(session, project_id)
    return _env(
        [
            {
                "id": c.id,
                "name": c.name,
                "source_format": c.source_format,
                "notes": c.notes,
                "warnings": c.imported_warnings_json,
                "created_at": c.created_at.isoformat(),
            }
            for c in rows
        ],
        request,
    )


@api_lab_router.post("/projects/{project_id}/api-collections", status_code=status.HTTP_201_CREATED)
def api_create_collection(
    project_id: str,
    body: CollectionCreateRequest,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    c = create_collection(session, project_id, name=body.name, notes=body.notes)
    return _env({"id": c.id, "name": c.name, "source_format": c.source_format}, request)


@api_lab_router.post(
    "/projects/{project_id}/api-collections/import", status_code=status.HTTP_201_CREATED
)
def api_import_postman(
    project_id: str,
    body: PostmanImportPayload,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    raw = json.dumps(body.collection).encode("utf-8")
    data = import_postman_collection_static(
        session,
        project_id,
        raw_bytes=raw,
        collection_name_override=body.name_override,
        collection_id=body.collection_id,
        mode=body.mode,
    )
    return _env(data, request)


@api_lab_router.post(
    "/projects/{project_id}/api-collections/import-openapi",
    status_code=status.HTTP_201_CREATED,
)
def api_import_openapi(
    project_id: str,
    body: OpenApiImportPayload,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    raw = json.dumps(body.spec).encode("utf-8")
    data = import_openapi_spec_static(
        session,
        project_id,
        raw_bytes=raw,
        collection_name_override=body.name_override,
        collection_id=body.collection_id,
        mode=body.mode,
    )
    return _env(data, request)


@api_lab_router.post("/projects/{project_id}/api-collections/sync-openapi-url")
def api_sync_openapi_url(
    project_id: str,
    body: OpenApiUrlSyncPayload,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    data = fetch_openapi_spec_from_env(
        session,
        settings,
        project_id,
        environment_id=body.environment_id,
        spec_path_or_url=body.spec_path_or_url,
        collection_name_override=body.name_override,
        collection_id=body.collection_id,
        mode=body.mode,
    )
    return _env(data, request)


@api_lab_router.get("/projects/{project_id}/api-requests")
def api_get_requests(
    project_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    return _env(list_api_requests(session, project_id), request)


@api_lab_router.post("/projects/{project_id}/api-requests", status_code=status.HTTP_201_CREATED)
def api_post_request(
    project_id: str,
    body: ApiRequestCreateBody,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    req, rev = create_api_request(
        session,
        project_id,
        collection_id=body.collection_id,
        name=body.name,
        method=body.method,
        path=body.path,
        query=body.query,
        headers=body.headers,
        body_json=body.body,
        secret_refs=body.secret_refs,
        assertions=body.assertions,
        allow_mutations=body.allow_mutations,
    )
    return _env(
        {
            "id": req.id,
            "display_id": req.display_id,
            "name": req.name,
            "version": req.version,
            "revision_no": rev.revision_no,
            "method": rev.method,
            "path": rev.path,
        },
        request,
    )


@api_lab_router.patch("/projects/{project_id}/api-requests/{request_id}")
def api_patch_request(
    project_id: str,
    request_id: str,
    body: ApiRequestReviseBody,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    req, rev = revise_api_request(
        session,
        project_id,
        request_id,
        expected_version=body.expected_version,
        name=body.name,
        method=body.method,
        path=body.path,
        query=body.query,
        headers=body.headers,
        body_json=body.body,
        secret_refs=body.secret_refs,
        assertions=body.assertions,
        allow_mutations=body.allow_mutations,
    )
    return _env(
        {
            "id": req.id,
            "display_id": req.display_id,
            "version": req.version,
            "revision_no": rev.revision_no,
        },
        request,
    )


@api_lab_router.post("/projects/{project_id}/api-requests/{request_id}/approve")
def api_approve_request(
    project_id: str,
    request_id: str,
    body: ApiApproveBody,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    app_rec = approve_api_request(
        session,
        settings,
        project_id,
        request_id,
        environment_id=body.environment_id,
        build_id=body.build_id,
        allow_mutations=body.allow_mutations,
    )
    return _env(
        {
            "approval_id": app_rec.id,
            "plan_hash": app_rec.plan_hash,
            "scope_origin": app_rec.scope_origin,
            "allow_mutations": app_rec.allow_mutations,
            "expires_at": app_rec.expires_at.isoformat(),
        },
        request,
    )


@api_lab_router.post("/projects/{project_id}/api-requests/{request_id}/run")
def api_execute_request(
    project_id: str,
    request_id: str,
    body: ApiExecuteBody,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    data = execute_approved_api_request(
        session,
        settings,
        project_id,
        request_id,
        approval_id=body.approval_id,
        variables=body.variables,
        secrets=body.secrets,
    )
    return _env(data, request)


@api_lab_router.post("/projects/{project_id}/api-requests/variants")
def api_preview_variants(
    project_id: str,
    body: ApiVariantsBody,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    variants = preview_api_variants(
        session, project_id, base_body=body.base_body, field_contracts=body.field_contracts
    )
    return _env({"variants": variants}, request)


@api_lab_router.post("/projects/{project_id}/browser/observations/{observation_id}/api-draft")
def api_draft_from_obs(
    project_id: str,
    observation_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    return _env(create_api_draft_from_observation(session, project_id, observation_id), request)


@api_lab_router.get("/projects/{project_id}/api-runs")
def api_get_runs(
    project_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    return _env(list_api_runs(session, project_id), request)


@api_lab_router.post("/projects/{project_id}/api-runs/compare")
def api_post_compare_runs(
    project_id: str,
    body: ApiCompareBody,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    return _env(
        compare_api_runs(
            session,
            project_id,
            baseline_run_id=body.baseline_run_id,
            current_run_id=body.current_run_id,
        ),
        request,
    )


@api_lab_router.get("/projects/{project_id}/api-runs/{run_id}/export")
def api_export_run(
    project_id: str,
    run_id: str,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    _gate(settings)
    blob = export_api_run_csv(session, project_id, run_id)
    return Response(
        content=blob,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="api_run_{run_id[:8]}.csv"'},
    )
