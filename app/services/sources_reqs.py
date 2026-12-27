"""Source document ingestion/extraction and versioned requirement services (FR-102, FR-103)."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import Module, Requirement, RequirementRevision, SourceDocument
from app.db.repositories import (
    get_project_or_404,
    get_scoped_or_404,
    next_display_id,
    record_audit_event,
)
from app.domain.enums import ConflictError, ExtractionStatus, ValidationError
from app.domain.time_utils import new_id, utc_now
from app.evidence.extractors import extract_source_text
from app.evidence.storage import compute_sha256, write_bytes_atomic
from app.policy.scope import sanitize_display_filename


def create_pasted_source(
    session: Session,
    settings: Settings,
    project_id: str,
    *,
    filename: str,
    text: str,
    source_group_id: str | None = None,
) -> SourceDocument:
    get_project_or_404(session, project_id)
    cleaned = text.strip()
    if not cleaned:
        raise ValidationError("Pasted source text cannot be empty.")
    if len(cleaned) > settings.max_extracted_chars:
        raise ValidationError(
            f"Pasted text exceeds the maximum limit of {settings.max_extracted_chars:,} characters."
        )
    raw = cleaned.encode("utf-8")
    safe_name = sanitize_display_filename(filename or "pasted_requirement.md")
    if not safe_name.lower().endswith((".txt", ".md", ".markdown")):
        safe_name = f"{safe_name}.md"
    group_id = source_group_id or new_id()
    rev_no = _next_source_revision(session, project_id, group_id)
    sha256 = compute_sha256(raw)

    doc = SourceDocument(
        project_id=project_id,
        source_group_id=group_id,
        filename=safe_name,
        mime_type="text/markdown"
        if safe_name.lower().endswith((".md", ".markdown"))
        else "text/plain",
        sha256=sha256,
        storage_key=None,
        size_bytes=len(raw),
        revision_no=rev_no,
        extracted_text=cleaned,
        extraction_status=ExtractionStatus.EXTRACTED.value,
        extraction_error="",
    )
    session.add(doc)
    session.flush()
    record_audit_event(
        session,
        project_id=project_id,
        event_type="source_created",
        object_type="source_document",
        object_id=doc.id,
        details={"filename": doc.filename, "revision": rev_no, "size_bytes": len(raw)},
    )
    session.commit()
    session.refresh(doc)
    return doc


def create_uploaded_source(
    session: Session,
    settings: Settings,
    project_id: str,
    *,
    filename: str,
    data: bytes,
    source_group_id: str | None = None,
) -> SourceDocument:
    get_project_or_404(session, project_id)
    safe_name = sanitize_display_filename(filename)
    extraction = extract_source_text(
        safe_name,
        data,
        max_bytes=settings.max_upload_bytes,
        max_chars=settings.max_extracted_chars,
        max_pdf_pages=settings.max_pdf_pages,
    )
    storage_key, sha256 = write_bytes_atomic(
        settings.sources_dir, project_id, extraction.extension, data
    )
    group_id = source_group_id or new_id()
    rev_no = _next_source_revision(session, project_id, group_id)

    doc = SourceDocument(
        project_id=project_id,
        source_group_id=group_id,
        filename=safe_name,
        mime_type=extraction.mime_type,
        sha256=sha256,
        storage_key=storage_key,
        size_bytes=len(data),
        revision_no=rev_no,
        page_count=extraction.page_count,
        extracted_text=extraction.extracted_text,
        extraction_status=ExtractionStatus.EXTRACTED.value,
        extraction_error="",
    )
    session.add(doc)
    session.flush()
    record_audit_event(
        session,
        project_id=project_id,
        event_type="source_uploaded",
        object_type="source_document",
        object_id=doc.id,
        details={"filename": doc.filename, "revision": rev_no, "mime_type": doc.mime_type},
    )
    session.commit()
    session.refresh(doc)
    return doc


def _next_source_revision(session: Session, project_id: str, group_id: str) -> int:
    current = session.execute(
        select(func.max(SourceDocument.revision_no)).where(
            SourceDocument.project_id == project_id,
            SourceDocument.source_group_id == group_id,
        )
    ).scalar_one_or_none()
    return int(current or 0) + 1


def list_sources(session: Session, project_id: str) -> list[SourceDocument]:
    get_project_or_404(session, project_id)
    return list(
        session.execute(
            select(SourceDocument)
            .where(SourceDocument.project_id == project_id)
            .order_by(SourceDocument.created_at.desc())
        )
        .scalars()
        .all()
    )


def create_requirement(
    session: Session,
    project_id: str,
    *,
    title: str,
    content: str,
    module_id: str | None = None,
    source_document_id: str | None = None,
    source_locator: str = "",
    assumptions: list[str] | None = None,
    questions: list[str] | None = None,
    roles: list[str] | None = None,
    preconditions: list[str] | None = None,
    business_rules: list[str] | None = None,
    dependencies: list[str] | None = None,
    risk_areas: list[str] | None = None,
    approve: bool = False,
) -> tuple[Requirement, RequirementRevision]:
    get_project_or_404(session, project_id)
    clean_title = title.strip()
    clean_content = content.strip()
    if not clean_title or not clean_content:
        raise ValidationError("Requirement title and content are required.")
    if module_id is not None:
        get_scoped_or_404(session, Module, project_id, module_id, "Module")
    if source_document_id is not None:
        get_scoped_or_404(
            session, SourceDocument, project_id, source_document_id, "Source document"
        )

    display_id = next_display_id(session, project_id, "requirement", "REQ")
    req = Requirement(
        project_id=project_id,
        module_id=module_id,
        display_id=display_id,
        title=clean_title,
        version=1,
    )
    session.add(req)
    session.flush()

    rev = RequirementRevision(
        project_id=project_id,
        requirement_id=req.id,
        revision_no=1,
        content=clean_content,
        source_document_id=source_document_id,
        source_locator=source_locator.strip(),
        assumptions_json=assumptions or [],
        questions_json=questions or [],
        roles_json=roles or [],
        preconditions_json=preconditions or [],
        business_rules_json=business_rules or [],
        dependencies_json=dependencies or [],
        risk_areas_json=risk_areas or [],
        approved_at=utc_now() if approve else None,
    )
    session.add(rev)
    session.flush()
    req.current_revision_id = rev.id
    record_audit_event(
        session,
        project_id=project_id,
        event_type="requirement_created",
        object_type="requirement",
        object_id=req.id,
        details={"display_id": display_id, "revision_no": 1},
    )
    session.commit()
    session.refresh(req)
    session.refresh(rev)
    return req, rev


def update_requirement(
    session: Session,
    project_id: str,
    requirement_id: str,
    *,
    expected_version: int,
    title: str | None = None,
    content: str | None = None,
    module_id: str | None = None,
    source_locator: str | None = None,
    assumptions: list[str] | None = None,
    questions: list[str] | None = None,
    roles: list[str] | None = None,
    preconditions: list[str] | None = None,
    business_rules: list[str] | None = None,
    dependencies: list[str] | None = None,
    risk_areas: list[str] | None = None,
    approve: bool = False,
    archived: bool | None = None,
) -> tuple[Requirement, RequirementRevision]:
    req = get_scoped_or_404(session, Requirement, project_id, requirement_id, "Requirement")
    if req.version != expected_version:
        raise ConflictError(
            f"Requirement was modified (expected version {expected_version}, current {req.version})."
        )
    if module_id is not None:
        get_scoped_or_404(session, Module, project_id, module_id, "Module")
        req.module_id = module_id
    if title is not None:
        clean_title = title.strip()
        if not clean_title:
            raise ValidationError("Requirement title cannot be empty.")
        req.title = clean_title
    if archived is not None:
        req.archived_at = utc_now() if archived else None

    current_rev = (
        session.get(RequirementRevision, req.current_revision_id)
        if req.current_revision_id
        else None
    )
    max_rev = session.execute(
        select(func.max(RequirementRevision.revision_no)).where(
            RequirementRevision.requirement_id == req.id
        )
    ).scalar_one_or_none()
    next_rev_no = int(max_rev or 0) + 1

    new_rev = RequirementRevision(
        project_id=project_id,
        requirement_id=req.id,
        revision_no=next_rev_no,
        content=content.strip()
        if content is not None
        else (current_rev.content if current_rev else ""),
        source_document_id=current_rev.source_document_id if current_rev else None,
        source_locator=(
            source_locator.strip()
            if source_locator is not None
            else (current_rev.source_locator if current_rev else "")
        ),
        assumptions_json=(
            assumptions
            if assumptions is not None
            else (current_rev.assumptions_json if current_rev else [])
        ),
        questions_json=(
            questions
            if questions is not None
            else (current_rev.questions_json if current_rev else [])
        ),
        roles_json=roles if roles is not None else (current_rev.roles_json if current_rev else []),
        preconditions_json=(
            preconditions
            if preconditions is not None
            else (current_rev.preconditions_json if current_rev else [])
        ),
        business_rules_json=(
            business_rules
            if business_rules is not None
            else (current_rev.business_rules_json if current_rev else [])
        ),
        dependencies_json=(
            dependencies
            if dependencies is not None
            else (current_rev.dependencies_json if current_rev else [])
        ),
        risk_areas_json=(
            risk_areas
            if risk_areas is not None
            else (current_rev.risk_areas_json if current_rev else [])
        ),
        approved_at=utc_now() if approve else None,
    )
    session.add(new_rev)
    session.flush()
    req.current_revision_id = new_rev.id
    req.version += 1
    req.updated_at = utc_now()
    record_audit_event(
        session,
        project_id=project_id,
        event_type="requirement_revised",
        object_type="requirement",
        object_id=req.id,
        details={"display_id": req.display_id, "revision_no": next_rev_no},
    )
    session.commit()
    session.refresh(req)
    session.refresh(new_rev)
    return req, new_rev


def list_requirements(
    session: Session,
    project_id: str,
    *,
    search: str = "",
    module_id: str | None = None,
    include_archived: bool = False,
) -> list[tuple[Requirement, RequirementRevision | None]]:
    get_project_or_404(session, project_id)
    stmt = (
        select(Requirement)
        .where(Requirement.project_id == project_id)
        .order_by(Requirement.created_at.desc())
    )
    if not include_archived:
        stmt = stmt.where(Requirement.archived_at.is_(None))
    if module_id is not None:
        stmt = stmt.where(Requirement.module_id == module_id)
    if search.strip():
        like = f"%{search.strip()}%"
        stmt = stmt.where((Requirement.display_id.ilike(like)) | (Requirement.title.ilike(like)))
    reqs = list(session.execute(stmt).scalars().all())
    rev_ids = [r.current_revision_id for r in reqs if r.current_revision_id]
    revs_map: dict[str, RequirementRevision] = {}
    if rev_ids:
        for rev in session.execute(
            select(RequirementRevision).where(RequirementRevision.id.in_(rev_ids))
        ).scalars():
            revs_map[rev.id] = rev
    return [(r, revs_map.get(r.current_revision_id or "")) for r in reqs]
