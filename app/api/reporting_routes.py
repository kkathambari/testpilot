"""Phase 5 FastAPI routes (gated behind ENABLE_REPORTING=true): Workspace, Reports, Backups."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.auth import require_token
from app.config import Settings, get_settings
from app.db.session import get_db
from app.domain.enums import CapabilityUnavailableError
from app.services.reporting_service import (
    complete_run,
    compute_dashboard_metrics,
    create_bug_draft_from_finding,
    create_run_with_snapshots,
    create_suite,
    create_verified_backup,
    export_report_csv,
    find_similar_bugs_polarity_aware,
    generate_qa_report,
    get_pilot_comparison_dashboard,
    list_runs_with_metrics,
    list_suites,
    list_unified_findings,
    record_pilot_comparison,
    record_run_case_result,
    retry_run_case,
    verify_backup_staged,
)

reporting_router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_token)])


def _gate(settings: Settings) -> None:
    if not settings.enable_reporting:
        raise CapabilityUnavailableError(
            "QA Workspace & Reporting (Phase 5) is disabled. Set ENABLE_REPORTING=true in .env to enable."
        )


def _env(data: Any, request: Request) -> dict[str, Any]:
    return {"data": data, "meta": {"request_id": getattr(request.state, "request_id", "")}}


class BugDraftFromFindingBody(BaseModel):
    severity: str | None = None
    priority: str | None = None
    module_id: str | None = None


class SuiteCreateBody(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    description: str = ""
    case_ids: list[str] = Field(default_factory=list)


class RunCreateBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    case_ids: list[str] = Field(min_length=1)
    environment_id: str | None = None
    build_id: str | None = None
    suite_id: str | None = None
    mode: str = "manual"


class RunCaseRecordBody(BaseModel):
    status: str
    actual_result: str = ""
    reason: str = ""
    duration_ms: int | None = Field(default=None, ge=0)


class ReportSummaryBody(BaseModel):
    start_date: date
    end_date: date
    timezone: str = "Asia/Kolkata"
    tester_notes: str = ""


class BackupVerifyBody(BaseModel):
    backup_path: str
    staged_dir: str


class PilotComparisonBody(BaseModel):
    module_name: str = Field(min_length=1, max_length=200)
    manual_minutes: int = Field(ge=0)
    assisted_minutes: int = Field(ge=0)
    confirmed_defects: int = Field(default=0, ge=0)
    false_positives: int = Field(default=0, ge=0)
    defects_missed: int = Field(default=0, ge=0)
    notes: str = ""


@reporting_router.get("/reporting/capability")
def api_reporting_capability(
    request: Request, settings: Settings = Depends(get_settings)
) -> dict[str, Any]:
    return _env({"enabled": settings.enable_reporting}, request)


@reporting_router.get("/projects/{project_id}/findings/inbox")
def api_findings_inbox(
    project_id: str,
    request: Request,
    status_filter: str | None = None,
    category: str | None = None,
    rule_prefix: str | None = None,
    build_id: str | None = None,
    search: str | None = None,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    items = list_unified_findings(
        session,
        project_id,
        status=status_filter,
        category=category,
        rule_prefix=rule_prefix,
        build_id=build_id,
        search=search,
    )
    return _env(items, request)


@reporting_router.post(
    "/projects/{project_id}/findings/{finding_id}/bug-draft",
    status_code=status.HTTP_201_CREATED,
)
def api_finding_to_bug(
    project_id: str,
    finding_id: str,
    body: BugDraftFromFindingBody,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    data = create_bug_draft_from_finding(
        session,
        project_id,
        finding_id,
        severity=body.severity,
        priority=body.priority,
        module_id=body.module_id,
    )
    return _env(data, request)


@reporting_router.get("/projects/{project_id}/bugs/{bug_id}/similar")
def api_similar_bugs(
    project_id: str,
    bug_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    return _env(find_similar_bugs_polarity_aware(session, project_id, bug_id), request)


@reporting_router.get("/projects/{project_id}/suites")
def api_get_suites(
    project_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    return _env(list_suites(session, project_id), request)


@reporting_router.post("/projects/{project_id}/suites", status_code=status.HTTP_201_CREATED)
def api_post_suite(
    project_id: str,
    body: SuiteCreateBody,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    return _env(
        create_suite(
            session,
            project_id,
            name=body.name,
            description=body.description,
            case_ids=body.case_ids,
        ),
        request,
    )


@reporting_router.get("/projects/{project_id}/runs")
def api_get_runs(
    project_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    return _env(list_runs_with_metrics(session, project_id), request)


@reporting_router.post("/projects/{project_id}/runs", status_code=status.HTTP_201_CREATED)
def api_post_run(
    project_id: str,
    body: RunCreateBody,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    data = create_run_with_snapshots(
        session,
        project_id,
        name=body.name,
        case_ids=body.case_ids,
        environment_id=body.environment_id,
        build_id=body.build_id,
        suite_id=body.suite_id,
        mode=body.mode,
    )
    return _env(data, request)


@reporting_router.post("/projects/{project_id}/runs/{run_id}/cases/{run_case_id}/record")
def api_record_run_case(
    project_id: str,
    run_id: str,
    run_case_id: str,
    body: RunCaseRecordBody,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    return _env(
        record_run_case_result(
            session,
            project_id,
            run_id,
            run_case_id,
            status=body.status,
            actual_result=body.actual_result,
            reason=body.reason,
            duration_ms=body.duration_ms,
        ),
        request,
    )


@reporting_router.post("/projects/{project_id}/runs/{run_id}/cases/{run_case_id}/retry")
def api_retry_run_case(
    project_id: str,
    run_id: str,
    run_case_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    return _env(retry_run_case(session, project_id, run_id, run_case_id), request)


@reporting_router.post("/projects/{project_id}/runs/{run_id}/complete")
def api_complete_run(
    project_id: str,
    run_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    return _env(complete_run(session, project_id, run_id), request)


@reporting_router.get("/projects/{project_id}/metrics/dashboard")
def api_dashboard_metrics(
    project_id: str,
    request: Request,
    build_id: str | None = None,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    return _env(compute_dashboard_metrics(session, project_id, build_id=build_id), request)


@reporting_router.post("/projects/{project_id}/reports/summary")
def api_report_summary(
    project_id: str,
    body: ReportSummaryBody,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    data = generate_qa_report(
        session,
        project_id,
        start_date=body.start_date,
        end_date=body.end_date,
        tz_name=body.timezone,
        tester_notes=body.tester_notes,
    )
    return _env(data, request)


@reporting_router.post("/projects/{project_id}/reports/export-csv")
def api_report_export_csv(
    project_id: str,
    body: ReportSummaryBody,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    _gate(settings)
    rep = generate_qa_report(
        session,
        project_id,
        start_date=body.start_date,
        end_date=body.end_date,
        tz_name=body.timezone,
        tester_notes=body.tester_notes,
    )
    blob = export_report_csv(rep)
    return Response(
        content=blob,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="qa_report_{body.start_date}_{body.end_date}.csv"'
        },
    )


@reporting_router.post("/backups/create", status_code=status.HTTP_201_CREATED)
def api_backup_create(
    request: Request, settings: Settings = Depends(get_settings)
) -> dict[str, Any]:
    _gate(settings)
    return _env(create_verified_backup(settings), request)


@reporting_router.post("/backups/verify")
def api_backup_verify(
    body: BackupVerifyBody,
    request: Request,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    return _env(verify_backup_staged(Path(body.backup_path), Path(body.staged_dir)), request)


@reporting_router.get("/projects/{project_id}/pilot/comparisons")
def api_get_pilot_comparisons(
    project_id: str,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    return _env(get_pilot_comparison_dashboard(session, project_id), request)


@reporting_router.post(
    "/projects/{project_id}/pilot/comparisons", status_code=status.HTTP_201_CREATED
)
def api_post_pilot_comparison(
    project_id: str,
    body: PilotComparisonBody,
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _gate(settings)
    return _env(
        record_pilot_comparison(
            session,
            project_id,
            module_name=body.module_name,
            manual_minutes=body.manual_minutes,
            assisted_minutes=body.assisted_minutes,
            confirmed_defects=body.confirmed_defects,
            false_positives=body.false_positives,
            defects_missed=body.defects_missed,
            notes=body.notes,
        ),
        request,
    )
