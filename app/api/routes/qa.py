"""Sources, requirements, test cases, and bugs endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile, status
from sqlalchemy.orm import Session

from app.api.routes.common import _envelope
from app.api.schemas import (
    BugCreate,
    BugTransitionRequest,
    BugUpdate,
    CaseApprovalRequest,
    CaseBulkActionRequest,
    CaseCreate,
    CaseUpdate,
    PastedSourceCreate,
    RequirementCreate,
    RequirementUpdate,
)
from app.config import Settings, get_settings
from app.db.models import (
    Bug,
    CaseRevision,
    Requirement,
    RequirementRevision,
    SourceDocument,
    TestCase,
)
from app.db.repositories import get_scoped_or_404
from app.db.session import get_db
from app.domain.enums import (
    NotFoundError,
)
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
from app.services.sources_reqs import (
    create_pasted_source,
    create_requirement,
    create_uploaded_source,
    list_requirements,
    list_sources,
    update_requirement,
)

router = APIRouter()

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


