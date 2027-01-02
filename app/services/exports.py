"""CSV (UTF-8 BOM) and XLSX export with stable columns and formula-injection protection (FR-107)."""

from __future__ import annotations

import csv
import io
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import (
    Bug,
    CaseRequirement,
    CaseRevision,
    ExportRecord,
    Module,
    Project,
    Requirement,
    RequirementRevision,
    TestCase,
    Workflow,
)
from app.db.repositories import get_project_or_404, record_audit_event
from app.domain.enums import CaseLifecycle, ValidationError
from app.domain.time_utils import format_local
from app.evidence.storage import write_bytes_atomic
from app.policy.redaction import redact_for_export

# Stable export column schemas (SRS Section 12.1)
CASE_STEP_COLUMNS = [
    "Case ID",
    "Project",
    "Module",
    "Requirement IDs",
    "Title",
    "Type",
    "Priority",
    "Preconditions",
    "Step No",
    "Action",
    "Test Data Ref",
    "Expected Step Result",
    "Expected Summary",
    "Revision",
    "Review Status",
]

CASE_SUMMARY_COLUMNS = [
    "Case ID",
    "Project",
    "Module",
    "Requirement IDs",
    "Title",
    "Type",
    "Priority",
    "Preconditions",
    "Step Count",
    "Expected Summary",
    "Revision",
    "Review Status",
]

BUG_COLUMNS = [
    "Bug ID",
    "Module",
    "Title",
    "Description",
    "Preconditions",
    "Steps",
    "Expected",
    "Actual",
    "Environment",
    "Build",
    "Severity",
    "Priority",
    "Status",
    "Reproducibility",
    "Linked Case",
    "Linked Workflow",
    "Linked Requirement",
    "Evidence IDs",
    "Created At",
    "Updated At",
    "Retest Note",
]


def _write_csv_bytes(headers: list[str], rows: list[list[Any]]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(headers)
    for row in rows:
        writer.writerow([redact_for_export(val) for val in row])
    # UTF-8 with BOM for Windows Excel compatibility (Section 12.1)
    return buf.getvalue().encode("utf-8-sig")


def _write_xlsx_bytes(sheets: list[tuple[str, list[str], list[list[Any]]]]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    first = True
    for sheet_name, headers, rows in sheets:
        ws = wb.active if first else wb.create_sheet(title=sheet_name)
        first = False
        assert ws is not None
        ws.title = sheet_name
        ws.append(headers)
        for row in rows:
            safe_row = [redact_for_export(val) for val in row]
            ws.append(safe_row)
        # Force all cells to text format so formula-like strings remain literal text (FR-107).
        for row_cells in ws.iter_rows(min_row=2):
            for cell in row_cells:
                cell.number_format = "@"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _collect_case_rows(
    session: Session,
    project: Project,
    *,
    scope: str = "approved",
    case_ids: list[str] | None = None,
) -> tuple[list[list[Any]], list[list[Any]]]:
    stmt = (
        select(TestCase, CaseRevision)
        .join(CaseRevision, CaseRevision.id == TestCase.current_revision_id)
        .where(TestCase.project_id == project.id, TestCase.archived_at.is_(None))
    )
    if scope == "approved":
        stmt = stmt.where(TestCase.lifecycle == CaseLifecycle.APPROVED.value)
    elif scope == "draft":
        stmt = stmt.where(TestCase.lifecycle == CaseLifecycle.DRAFT.value)
    if case_ids:
        stmt = stmt.where(TestCase.id.in_(case_ids))
    rows = session.execute(stmt.order_by(TestCase.display_id.asc())).all()

    modules = {
        m.id: m.name
        for m in session.execute(select(Module).where(Module.project_id == project.id))
        .scalars()
        .all()
    }
    rev_ids = [rev.id for _, rev in rows]
    req_map: dict[str, list[str]] = {}
    if rev_ids:
        links = session.execute(
            select(CaseRequirement.case_revision_id, Requirement.display_id)
            .select_from(CaseRequirement)
            .join(
                RequirementRevision,
                RequirementRevision.id == CaseRequirement.requirement_revision_id,
            )
            .join(Requirement, Requirement.id == RequirementRevision.requirement_id)
            .where(
                CaseRequirement.case_revision_id.in_(rev_ids),
                Requirement.project_id == project.id,
            )
        ).all()
        for c_rev_id, display_id in links:
            req_map.setdefault(c_rev_id, []).append(display_id)

    summary_rows: list[list[Any]] = []
    step_rows: list[list[Any]] = []
    for tc, rev in rows:
        mod_name = modules.get(tc.module_id or "", "")
        req_ids_str = ", ".join(sorted(set(req_map.get(rev.id, []))))
        preconds = "; ".join(rev.preconditions_json)
        summary_rows.append(
            [
                tc.display_id,
                project.name,
                mod_name,
                req_ids_str,
                rev.title,
                rev.case_type,
                rev.priority,
                preconds,
                len(rev.steps_json),
                rev.expected_summary,
                rev.revision_no,
                rev.review_status,
            ]
        )
        for idx, step in enumerate(rev.steps_json, start=1):
            step_rows.append(
                [
                    tc.display_id,
                    project.name,
                    mod_name,
                    req_ids_str,
                    rev.title,
                    rev.case_type,
                    rev.priority,
                    preconds,
                    idx,
                    step.get("action", ""),
                    step.get("data_ref") or "",
                    step.get("expected", ""),
                    rev.expected_summary,
                    rev.revision_no,
                    rev.review_status,
                ]
            )
    return summary_rows, step_rows


def _collect_bug_rows(
    session: Session,
    project: Project,
    *,
    scope: str = "all",
    bug_ids: list[str] | None = None,
) -> list[list[Any]]:
    stmt = select(Bug).where(Bug.project_id == project.id, Bug.archived_at.is_(None))
    if scope == "draft":
        stmt = stmt.where(Bug.status == "Draft")
    elif scope == "reviewed":
        stmt = stmt.where(Bug.status != "Draft")
    if bug_ids:
        stmt = stmt.where(Bug.id.in_(bug_ids))
    bugs = list(session.execute(stmt.order_by(Bug.display_id.asc())).scalars().all())

    modules = {
        m.id: m.name
        for m in session.execute(select(Module).where(Module.project_id == project.id))
        .scalars()
        .all()
    }
    cases = {
        tc.id: tc.display_id
        for tc in session.execute(select(TestCase).where(TestCase.project_id == project.id))
        .scalars()
        .all()
    }
    reqs = {
        r.id: r.display_id
        for r in session.execute(select(Requirement).where(Requirement.project_id == project.id))
        .scalars()
        .all()
    }
    wf_by_case: dict[str, tuple[str, str]] = {}
    for wf in (
        session.execute(
            select(Workflow).where(
                Workflow.project_id == project.id, Workflow.archived_at.is_(None)
            )
        )
        .scalars()
        .all()
    ):
        if wf.case_id:
            wf_by_case[wf.case_id] = (wf.display_id, reqs.get(wf.requirement_id or "", ""))

    rows: list[list[Any]] = []
    for bug in bugs:
        steps_text = "\n".join(f"{i}. {s}" for i, s in enumerate(bug.steps_json, start=1))
        linked_wf, linked_req = wf_by_case.get(bug.related_case_id or "", ("", ""))
        rows.append(
            [
                bug.display_id,
                modules.get(bug.module_id or "", ""),
                bug.title,
                bug.description,
                bug.preconditions,
                steps_text,
                bug.expected,
                bug.actual,
                bug.environment_label,
                bug.build_label,
                bug.severity,
                bug.priority,
                bug.status,
                bug.reproducibility,
                cases.get(bug.related_case_id or "", ""),
                linked_wf,
                linked_req,
                "",
                format_local(bug.created_at, project.timezone),
                format_local(bug.updated_at, project.timezone),
                bug.retest_note,
            ]
        )
    return rows


def generate_export(
    session: Session,
    settings: Settings,
    project_id: str,
    *,
    export_type: str,
    fmt: str,
    scope: str = "all",
    item_ids: list[str] | None = None,
) -> ExportRecord:
    project = get_project_or_404(session, project_id)
    norm_type = export_type.lower().strip()
    norm_fmt = fmt.lower().strip()
    if norm_type not in {"cases", "bugs"}:
        raise ValidationError("export_type must be 'cases' or 'bugs'.")
    if norm_fmt not in {"csv", "xlsx"}:
        raise ValidationError("format must be 'csv' or 'xlsx'.")

    if norm_type == "cases":
        summary_rows, step_rows = _collect_case_rows(
            session, project, scope=scope, case_ids=item_ids
        )
        if norm_fmt == "csv":
            payload = _write_csv_bytes(CASE_STEP_COLUMNS, step_rows)
        else:
            payload = _write_xlsx_bytes(
                [
                    ("Cases", CASE_SUMMARY_COLUMNS, summary_rows),
                    ("Steps", CASE_STEP_COLUMNS, step_rows),
                ]
            )
        row_count = len(summary_rows)
        filename = f"{project.key}_test_cases_{scope}.{norm_fmt}"
    else:
        bug_rows = _collect_bug_rows(session, project, scope=scope, bug_ids=item_ids)
        if norm_fmt == "csv":
            payload = _write_csv_bytes(BUG_COLUMNS, bug_rows)
        else:
            payload = _write_xlsx_bytes([("Bugs", BUG_COLUMNS, bug_rows)])
        row_count = len(bug_rows)
        filename = f"{project.key}_bugs_{scope}.{norm_fmt}"

    storage_key, sha256 = write_bytes_atomic(settings.exports_dir, project_id, norm_fmt, payload)
    record = ExportRecord(
        project_id=project_id,
        export_type=norm_type,
        format=norm_fmt,
        storage_key=storage_key,
        filename=filename,
        row_count=row_count,
        sha256=sha256,
    )
    session.add(record)
    session.flush()
    record_audit_event(
        session,
        project_id=project_id,
        event_type="export_created",
        object_type="export",
        object_id=record.id,
        details={
            "export_type": norm_type,
            "format": norm_fmt,
            "scope": scope,
            "row_count": row_count,
            "sha256": sha256,
        },
    )
    session.commit()
    session.refresh(record)
    return record
