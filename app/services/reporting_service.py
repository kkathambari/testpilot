"""Phase 5 domain services: unified Findings inbox, defect conversion, suites/runs, metrics, reports & backup.

Works completely offline with AI_PROVIDER=disabled (SRS v2.0 P5-01..P5-10).
All metrics are computed deterministically from SQLite — heuristic findings are NEVER counted as
asserted failures or requirement coverage.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import sqlite3
import zipfile
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import (
    Bug,
    BugEvent,
    BugLink,
    CaseRequirement,
    CaseRevision,
    Finding,
    Observation,
    PilotComparisonEntry,
    Requirement,
    RequirementRevision,
    Run,
    RunCase,
    Suite,
    SuiteCase,
    TestCase,
)
from app.db.repositories import get_project_or_404, get_scoped_or_404, record_audit_event
from app.domain.enums import (
    BugStatus,
    ConflictError,
    Priority,
    Reproducibility,
    RunOutcome,
    RunState,
    Severity,
    ValidationError,
)
from app.domain.outcomes import (
    OUTCOME_DESCRIPTIONS,
    is_product_defect_outcome,
    normalize_outcome,
)
from app.domain.time_utils import utc_now
from app.inspections.taxonomy import (
    classify_rule_to_category,
    normalize_confidence,
    normalize_severity,
)
from app.policy.redaction import redact_for_export
from app.services.bugs import create_bug, serialize_bug

_POSITIVE_WORDS = frozenset(
    {
        "valid",
        "accept",
        "accepted",
        "success",
        "allow",
        "allowed",
        "pass",
        "show",
        "present",
        "enabled",
    }
)
_NEGATIVE_WORDS = frozenset(
    {
        "invalid",
        "reject",
        "rejected",
        "fail",
        "deny",
        "denied",
        "error",
        "hide",
        "missing",
        "disabled",
        "blank",
        "empty",
    }
)


def _safe_csv(val: Any) -> str:
    return redact_for_export(val)


def _polarity(text: str) -> str:
    words = {w.strip(".,:;!?()[]{}\"'").lower() for w in text.split()}
    pos = len(words & _POSITIVE_WORDS)
    neg = len(words & _NEGATIVE_WORDS)
    if pos > neg:
        return "positive"
    if neg > pos:
        return "negative"
    return "neutral"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


# ---- P5-01: Unified Findings Inbox ----


def list_unified_findings(
    session: Session,
    project_id: str,
    *,
    status: str | None = None,
    category: str | None = None,
    rule_prefix: str | None = None,
    build_id: str | None = None,
    search: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    get_project_or_404(session, project_id)
    stmt = select(Finding).where(Finding.project_id == project_id)
    if status:
        stmt = stmt.where(Finding.status == status.upper().strip())
    if category:
        stmt = stmt.where(Finding.category == category.strip())
    if rule_prefix:
        stmt = stmt.where(Finding.rule_id.ilike(f"{rule_prefix.strip()}%"))
    if build_id:
        stmt = stmt.where(Finding.build_id == build_id)
    if search and search.strip():
        like = f"%{search.strip()}%"
        stmt = stmt.where(
            (Finding.title.ilike(like))
            | (Finding.actual.ilike(like))
            | (Finding.display_id.ilike(like))
        )
    rows = list(
        session.execute(stmt.order_by(Finding.created_at.desc()).limit(limit)).scalars().all()
    )
    out: list[dict[str, Any]] = []
    for f in rows:
        obs = session.get(Observation, f.observation_id) if f.observation_id else None
        out.append(
            {
                "id": f.id,
                "display_id": f.display_id,
                "source": obs.source if obs else "manual",
                "route": obs.route if obs else "",
                "viewport": obs.viewport if obs else "",
                "rule_id": f.rule_id,
                "category": f.category,
                "defect_category": classify_rule_to_category(f.rule_id).value,
                "title": f.title,
                "actual": f.actual,
                "expected": f.expected,
                "expected_source": f.expected_source,
                "status": f.status,
                "suspected_severity": f.suspected_severity,
                "severity": normalize_severity(f.suspected_severity).value,
                "confidence_label": f.confidence_label,
                "confidence": normalize_confidence(f.confidence_label).value,
                "rationale": f.rationale,
                "element_selector": f.element_selector,
                "repro_steps": f.repro_steps_json,
                "evidence_key": f.evidence_key,
                "fingerprint": f.fingerprint,
                "build_id": f.build_id,
                "version": f.version,
                "created_at": f.created_at.isoformat(),
            }
        )
    return out


# ---- P5-02 / P5-03: Deterministic Finding -> Defect Draft ----


def create_bug_draft_from_finding(
    session: Session,
    project_id: str,
    finding_id: str,
    *,
    severity: str | None = None,
    priority: str | None = None,
    module_id: str | None = None,
) -> dict[str, Any]:
    """Convert a Finding into a reviewable Draft Bug deterministically (no AI required)."""
    fnd = get_scoped_or_404(session, Finding, project_id, finding_id, "Finding")
    obs = session.get(Observation, fnd.observation_id) if fnd.observation_id else None

    route_info = f"Route: {obs.route}" if (obs and obs.route) else ""
    vp_info = f"Viewport: {obs.viewport}" if (obs and obs.viewport) else ""
    steps: list[str] = []
    if obs and obs.route:
        steps.append(
            f"Navigate to / call '{obs.route}'"
            + (f" (viewport {obs.viewport})" if obs.viewport else "")
            + "."
        )
    steps.append(f"Observe check '{fnd.rule_id}' ({fnd.category}).")

    # Never invent expected behavior when none is confirmed!
    if fnd.expected and fnd.expected.strip():
        expected_text = fnd.expected.strip()
        if fnd.expected_source:
            expected_text = f"{expected_text} [source: {fnd.expected_source}]"
    else:
        expected_text = "Needs clarification — no approved expectation recorded."

    sev_val = severity or fnd.suspected_severity or Severity.MEDIUM.value
    if sev_val not in {s.value for s in Severity}:
        sev_val = Severity.MEDIUM.value
    pri_val = priority or Priority.P2.value
    if pri_val not in {p.value for p in Priority}:
        pri_val = Priority.P2.value

    desc_parts = [
        p for p in [f"Derived from {fnd.display_id} ({fnd.rule_id}).", route_info, vp_info] if p
    ]
    if fnd.evidence_key:
        desc_parts.append(f"Evidence key: {fnd.evidence_key}")

    bug = create_bug(
        session,
        project_id,
        title=fnd.title,
        description=" ".join(desc_parts),
        preconditions="Authorized non-production test environment.",
        steps=steps,
        expected=expected_text,
        actual=fnd.actual,
        severity=sev_val,
        severity_rationale=f"Suggested from finding {fnd.display_id} (editable by tester).",
        priority=pri_val,
        priority_rationale="Default scheduling priority pending triage (editable).",
        reproducibility=Reproducibility.UNKNOWN.value,
        suspected_cause="",  # Never claim unverified cause!
        module_id=module_id,
        status=BugStatus.DRAFT.value,
        provenance={
            "origin": "finding_conversion",
            "finding_id": fnd.id,
            "finding_display_id": fnd.display_id,
            "observation_id": fnd.observation_id,
            "rule_id": fnd.rule_id,
            "defect_category": classify_rule_to_category(fnd.rule_id).value,
            "confidence": normalize_confidence(fnd.confidence_label).value,
            "severity": normalize_severity(sev_val).value,
            "priority": pri_val,
            "reproducibility": Reproducibility.UNKNOWN.value,
            "environment": obs.route if obs else "",
            "evidence_key": fnd.evidence_key,
            "ai_generated": False,
        },
        auto_commit=False,
    )
    session.add(
        BugLink(
            project_id=project_id,
            bug_id=bug.id,
            target_type="finding",
            target_id=fnd.id,
            link_kind="derived_from",
        )
    )
    session.commit()
    session.refresh(bug)
    return serialize_bug(bug)


# ---- P5-07: Polarity-Aware Duplicate Bug Suggestions ----


def find_similar_bugs_polarity_aware(
    session: Session, project_id: str, bug_id: str
) -> list[dict[str, Any]]:
    from difflib import SequenceMatcher

    target = get_scoped_or_404(session, Bug, project_id, bug_id, "Bug")
    norm_title = target.title.strip().lower()
    target_pol = _polarity(f"{target.title} {target.expected}")

    candidates = list(
        session.execute(
            select(Bug).where(
                Bug.project_id == project_id,
                Bug.id != target.id,
                Bug.archived_at.is_(None),
            )
        )
        .scalars()
        .all()
    )
    matches: list[dict[str, Any]] = []
    for bug in candidates:
        cand_pol = _polarity(f"{bug.title} {bug.expected}")
        # Never suggest opposite-polarity behaviors as duplicates!
        if target_pol != "neutral" and cand_pol != "neutral" and target_pol != cand_pol:
            continue
        score = SequenceMatcher(None, norm_title, bug.title.strip().lower()).ratio()
        if score >= 0.65:
            matches.append(
                {
                    "bug_id": bug.id,
                    "display_id": bug.display_id,
                    "title": bug.title,
                    "status": bug.status,
                    "similarity": round(score, 2),
                    "polarity": cand_pol,
                }
            )
    matches.sort(key=lambda x: float(x["similarity"]), reverse=True)
    return matches[:5]


# ---- P5-05 / P5-06: Suites & Immutable-Snapshot Runs ----


def create_suite(
    session: Session,
    project_id: str,
    *,
    name: str,
    description: str = "",
    case_ids: list[str] | None = None,
) -> dict[str, Any]:
    get_project_or_404(session, project_id)
    clean_name = name.strip()
    if not clean_name:
        raise ValidationError("Suite name is required.")
    suite = Suite(project_id=project_id, name=clean_name, description=description.strip())
    session.add(suite)
    session.flush()
    for idx, cid in enumerate(case_ids or []):
        get_scoped_or_404(session, TestCase, project_id, cid, "Test case")
        session.add(SuiteCase(suite_id=suite.id, case_id=cid, project_id=project_id, position=idx))
    session.commit()
    return {
        "id": suite.id,
        "name": suite.name,
        "description": suite.description,
        "case_count": len(case_ids or []),
    }


def list_suites(session: Session, project_id: str) -> list[dict[str, Any]]:
    get_project_or_404(session, project_id)
    suites = list(
        session.execute(
            select(Suite)
            .where(Suite.project_id == project_id, Suite.archived_at.is_(None))
            .order_by(Suite.created_at.desc())
        )
        .scalars()
        .all()
    )
    out = []
    for s in suites:
        cnt = int(
            session.execute(
                select(func.count()).select_from(SuiteCase).where(SuiteCase.suite_id == s.id)
            ).scalar_one()
        )
        out.append({"id": s.id, "name": s.name, "description": s.description, "case_count": cnt})
    return out


def create_run_with_snapshots(
    session: Session,
    project_id: str,
    *,
    name: str,
    case_ids: list[str],
    environment_id: str | None = None,
    build_id: str | None = None,
    suite_id: str | None = None,
    mode: str = "manual",
) -> dict[str, Any]:
    get_project_or_404(session, project_id)
    if not case_ids:
        raise ValidationError("At least one test case is required to create a run.")
    run = Run(
        project_id=project_id,
        suite_id=suite_id,
        environment_id=environment_id,
        build_id=build_id,
        name=name.strip() or "QA Run",
        mode=mode,
        state=RunState.DRAFT.value,
    )
    session.add(run)
    session.flush()
    created_cases = []
    for idx, cid in enumerate(case_ids):
        tc = get_scoped_or_404(session, TestCase, project_id, cid, "Test case")
        rev_id = tc.current_approved_revision_id or tc.current_revision_id
        rev = session.get(CaseRevision, rev_id) if rev_id else None
        if rev is None:
            raise ValidationError(f"Test case '{tc.display_id}' has no revision to snapshot.")
        snap = {
            "display_id": tc.display_id,
            "revision_no": rev.revision_no,
            "title": rev.title,
            "preconditions": rev.preconditions_json,
            "steps": rev.steps_json,
            "expected_summary": rev.expected_summary,
        }
        rc = RunCase(
            project_id=project_id,
            run_id=run.id,
            case_revision_id=rev.id,
            position=idx,
            snapshot_json=snap,
            status=RunOutcome.NOT_RUN.value,
            attempt_no=1,
        )
        session.add(rc)
        session.flush()
        created_cases.append(
            {
                "id": rc.id,
                "display_id": tc.display_id,
                "revision_no": rev.revision_no,
                "status": rc.status,
            }
        )
    session.commit()
    return {"id": run.id, "name": run.name, "state": run.state, "cases": created_cases}


def record_run_case_result(
    session: Session,
    project_id: str,
    run_id: str,
    run_case_id: str,
    *,
    status: str,
    actual_result: str = "",
    reason: str = "",
    duration_ms: int | None = None,
) -> dict[str, Any]:
    run = get_scoped_or_404(session, Run, project_id, run_id, "Run")
    rc = get_scoped_or_404(session, RunCase, project_id, run_case_id, "Run case")
    if rc.run_id != run.id:
        raise ValidationError("Run case does not belong to the specified run.")
    norm = status.lower().strip()
    if norm not in {o.value for o in RunOutcome}:
        raise ValidationError(f"Invalid outcome '{status}'.")
    if norm == RunOutcome.FAIL.value and not actual_result.strip():
        raise ValidationError("Actual result is required when recording FAIL.")
    if norm in {RunOutcome.BLOCKED.value, RunOutcome.SKIPPED.value} and not reason.strip():
        raise ValidationError(f"A reason is required when recording {norm.upper()}.")

    rc.status = norm
    rc.actual_result = actual_result.strip()
    rc.reason = reason.strip()
    rc.duration_ms = duration_ms
    rc.executed_at = utc_now()
    rc.version += 1
    if run.state == RunState.DRAFT.value:
        run.state = RunState.RUNNING.value
        run.started_at = utc_now()
    session.commit()
    return {
        "id": rc.id,
        "status": rc.status,
        "attempt_no": rc.attempt_no,
        "actual_result": rc.actual_result,
        "reason": rc.reason,
        "run_state": run.state,
    }


def retry_run_case(
    session: Session,
    project_id: str,
    run_id: str,
    run_case_id: str,
) -> dict[str, Any]:
    """Create a new attempt for a run case without overwriting prior attempt history."""
    run = get_scoped_or_404(session, Run, project_id, run_id, "Run")
    prev = get_scoped_or_404(session, RunCase, project_id, run_case_id, "Run case")
    if prev.run_id != run.id:
        raise ValidationError("Run case does not belong to the specified run.")
    max_att = session.execute(
        select(func.max(RunCase.attempt_no)).where(
            RunCase.run_id == run.id, RunCase.case_revision_id == prev.case_revision_id
        )
    ).scalar_one_or_none()
    new_rc = RunCase(
        project_id=project_id,
        run_id=run.id,
        case_revision_id=prev.case_revision_id,
        position=prev.position,
        snapshot_json=prev.snapshot_json,
        status=RunOutcome.NOT_RUN.value,
        attempt_no=int(max_att or 1) + 1,
    )
    session.add(new_rc)
    session.commit()
    session.refresh(new_rc)
    return {"id": new_rc.id, "attempt_no": new_rc.attempt_no, "status": new_rc.status}


def complete_run(session: Session, project_id: str, run_id: str) -> dict[str, Any]:
    run = get_scoped_or_404(session, Run, project_id, run_id, "Run")
    latest = _latest_run_cases(session, run.id)
    if any(rc.status == RunOutcome.NOT_RUN.value for rc in latest):
        raise ConflictError("Cannot complete run: one or more cases are still NOT_RUN.")
    run.state = RunState.COMPLETED.value
    run.completed_at = utc_now()
    session.commit()
    return {"id": run.id, "state": run.state, "metrics": compute_run_metrics(latest)}


def _latest_run_cases(session: Session, run_id: str) -> list[RunCase]:
    rows = list(
        session.execute(
            select(RunCase)
            .where(RunCase.run_id == run_id)
            .order_by(RunCase.position.asc(), RunCase.attempt_no.asc())
        )
        .scalars()
        .all()
    )
    by_rev: dict[str, RunCase] = {}
    for rc in rows:
        prev = by_rev.get(rc.case_revision_id)
        if prev is None or rc.attempt_no >= prev.attempt_no:
            by_rev[rc.case_revision_id] = rc
    return list(by_rev.values())


# ---- P5-08: Deterministic Metrics & Coverage (SRS Section 7.3) ----


def compute_run_metrics(latest_cases: list[RunCase]) -> dict[str, Any]:
    counts = {"pass": 0, "fail": 0, "blocked": 0, "skipped": 0, "not_run": 0}
    for rc in latest_cases:
        counts[rc.status] = counts.get(rc.status, 0) + 1
    planned = len(latest_cases)
    terminal = counts["pass"] + counts["fail"] + counts["blocked"] + counts["skipped"]
    denom_pf = counts["pass"] + counts["fail"]
    completion_pct = round((terminal / planned) * 100.0, 1) if planned > 0 else None
    pass_rate_pct = round((counts["pass"] / denom_pf) * 100.0, 1) if denom_pf > 0 else None
    return {
        "planned": planned,
        "terminal": terminal,
        "counts": counts,
        "completion_pct": completion_pct,
        "completion_display": f"{completion_pct}%" if completion_pct is not None else "N/A",
        "pass_rate_pct": pass_rate_pct,
        "pass_rate_display": f"{pass_rate_pct}%" if pass_rate_pct is not None else "N/A",
    }


def compute_dashboard_metrics(
    session: Session, project_id: str, *, build_id: str | None = None
) -> dict[str, Any]:
    """Compute exact deterministic metrics separating heuristic findings from asserted outcomes."""
    get_project_or_404(session, project_id)

    # 1) Asserted run outcomes (latest attempt per case revision per run)
    run_stmt = select(Run).where(Run.project_id == project_id)
    if build_id:
        run_stmt = run_stmt.where(Run.build_id == build_id)
    runs = list(session.execute(run_stmt).scalars().all())
    all_latest: list[RunCase] = []
    for r in runs:
        all_latest.extend(_latest_run_cases(session, r.id))
    run_metrics = compute_run_metrics(all_latest)

    # 2) Findings grouped by review status & category (NOT mixed into pass/fail!)
    f_stmt = select(Finding).where(Finding.project_id == project_id)
    if build_id:
        f_stmt = f_stmt.where(Finding.build_id == build_id)
    findings = list(session.execute(f_stmt).scalars().all())
    findings_by_status: dict[str, int] = {}
    findings_by_cat: dict[str, int] = {}
    for f in findings:
        findings_by_status[f.status] = findings_by_status.get(f.status, 0) + 1
        findings_by_cat[f.category] = findings_by_cat.get(f.category, 0) + 1

    # 3) Distinct bugs by status and severity
    bugs = list(
        session.execute(select(Bug).where(Bug.project_id == project_id, Bug.archived_at.is_(None)))
        .scalars()
        .all()
    )
    bugs_by_status: dict[str, int] = {}
    bugs_by_severity: dict[str, int] = {}
    for b in bugs:
        bugs_by_status[b.status] = bugs_by_status.get(b.status, 0) + 1
        bugs_by_severity[b.severity] = bugs_by_severity.get(b.severity, 0) + 1

    # 4) Requirement design & execution coverage (approved requirements only!)
    reqs = list(
        session.execute(
            select(Requirement).where(
                Requirement.project_id == project_id, Requirement.archived_at.is_(None)
            )
        )
        .scalars()
        .all()
    )
    approved_req_rev_ids: set[str] = set()
    for req in reqs:
        if req.current_revision_id:
            rrev = session.get(RequirementRevision, req.current_revision_id)
            if rrev and rrev.approved_at is not None:
                approved_req_rev_ids.add(rrev.id)

    design_covered: set[str] = set()
    exec_covered: set[str] = set()
    pf_case_rev_ids = {rc.case_revision_id for rc in all_latest if rc.status in {"pass", "fail"}}
    if approved_req_rev_ids:
        links = list(
            session.execute(
                select(CaseRequirement).where(
                    CaseRequirement.project_id == project_id,
                    CaseRequirement.requirement_revision_id.in_(approved_req_rev_ids),
                )
            )
            .scalars()
            .all()
        )
        for lnk in links:
            crev = session.get(CaseRevision, lnk.case_revision_id)
            if crev and crev.approved_at is not None:
                design_covered.add(lnk.requirement_revision_id)
            if lnk.case_revision_id in pf_case_rev_ids:
                exec_covered.add(lnk.requirement_revision_id)

    total_approved_reqs = len(approved_req_rev_ids)
    design_pct = (
        round(len(design_covered) / total_approved_reqs * 100.0, 1) if total_approved_reqs else None
    )
    exec_pct = (
        round(len(exec_covered) / total_approved_reqs * 100.0, 1) if total_approved_reqs else None
    )

    return {
        "runs_count": len(runs),
        "execution": run_metrics,
        "findings": {
            "total": len(findings),
            "by_status": findings_by_status,
            "by_category": findings_by_cat,
        },
        "bugs": {
            "total": len(bugs),
            "by_status": bugs_by_status,
            "by_severity": bugs_by_severity,
        },
        "coverage": {
            "approved_requirements": total_approved_reqs,
            "design_covered": len(design_covered),
            "design_pct": design_pct,
            "design_display": f"{design_pct}%" if design_pct is not None else "N/A",
            "execution_covered": len(exec_covered),
            "execution_pct": exec_pct,
            "execution_display": f"{exec_pct}%" if exec_pct is not None else "N/A",
        },
    }


# ---- P5-09: Daily / Weekly Report (Timezone-Accurate, Deterministic) ----


def _in_tz_window(ts: datetime | None, start_utc: datetime, end_utc: datetime) -> bool:
    if ts is None:
        return False
    aware = ts if ts.tzinfo is not None else ts.replace(tzinfo=UTC)
    return start_utc <= aware <= end_utc


def generate_qa_report(
    session: Session,
    project_id: str,
    *,
    start_date: date,
    end_date: date,
    tz_name: str = "Asia/Kolkata",
    tester_notes: str = "",
) -> dict[str, Any]:
    proj = get_project_or_404(session, project_id)
    tz = ZoneInfo(tz_name)
    start_local = datetime.combine(start_date, time.min, tzinfo=tz)
    end_local = datetime.combine(end_date, time.max, tzinfo=tz)
    start_utc = start_local.astimezone(UTC)
    end_utc = end_local.astimezone(UTC)

    executed = [
        rc
        for rc in session.execute(select(RunCase).where(RunCase.project_id == project_id))
        .scalars()
        .all()
        if _in_tz_window(rc.executed_at, start_utc, end_utc)
    ]
    exec_metrics = compute_run_metrics(executed)

    events = [
        ev
        for ev in session.execute(select(BugEvent).where(BugEvent.project_id == project_id))
        .scalars()
        .all()
        if _in_tz_window(ev.created_at, start_utc, end_utc)
    ]
    bug_events_summary = {
        "opened": sum(1 for e in events if e.to_status == BugStatus.OPEN.value),
        "verified": sum(1 for e in events if e.to_status == BugStatus.VERIFIED.value),
        "reopened": sum(1 for e in events if e.to_status == BugStatus.REOPENED.value),
        "closed": sum(1 for e in events if e.to_status == BugStatus.CLOSED.value),
    }

    findings = [
        f
        for f in session.execute(select(Finding).where(Finding.project_id == project_id))
        .scalars()
        .all()
        if _in_tz_window(f.created_at, start_utc, end_utc)
    ]
    pending_findings = sum(1 for f in findings if f.status in {"NEW", "NEEDS_REVIEW"})

    md_lines = [
        f"# QA Report — {proj.name} ({proj.key})",
        f"**Period**: {start_date.isoformat()} to {end_date.isoformat()} ({tz_name})",
        "",
        "## Executed Cases (Asserted)",
        f"- Planned/Recorded: {exec_metrics['planned']}",
        f"- Pass: {exec_metrics['counts']['pass']} | Fail: {exec_metrics['counts']['fail']} | Blocked: {exec_metrics['counts']['blocked']} | Skipped: {exec_metrics['counts']['skipped']}",
        f"- Pass Rate: {exec_metrics['pass_rate_display']} | Completion: {exec_metrics['completion_display']}",
        "",
        "## Defect Lifecycle Events",
        f"- Opened: {bug_events_summary['opened']} | Verified: {bug_events_summary['verified']} | Reopened: {bug_events_summary['reopened']} | Closed: {bug_events_summary['closed']}",
        "",
        "## Findings (Separate from Asserted Failures)",
        f"- New findings in period: {len(findings)} ({pending_findings} awaiting review)",
    ]
    if tester_notes.strip():
        md_lines.extend(["", "## Tester Notes", tester_notes.strip()])

    return {
        "project_key": proj.key,
        "period_start": start_date.isoformat(),
        "period_end": end_date.isoformat(),
        "timezone": tz_name,
        "execution": exec_metrics,
        "bug_events": bug_events_summary,
        "findings_count": len(findings),
        "findings_pending_review": pending_findings,
        "tester_notes": tester_notes.strip(),
        "markdown": "\n".join(md_lines),
    }


def export_report_csv(report: dict[str, Any]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["section", "metric", "value"])
    w.writerow(["meta", "project", _safe_csv(report["project_key"])])
    w.writerow(["meta", "period", _safe_csv(f"{report['period_start']}..{report['period_end']}")])
    w.writerow(["meta", "timezone", _safe_csv(report["timezone"])])
    for k, v in report["execution"]["counts"].items():
        w.writerow(["execution", k, _safe_csv(v)])
    w.writerow(["execution", "pass_rate", _safe_csv(report["execution"]["pass_rate_display"])])
    w.writerow(["execution", "completion", _safe_csv(report["execution"]["completion_display"])])
    for k, v in report["bug_events"].items():
        w.writerow(["bug_events", k, _safe_csv(v)])
    w.writerow(["findings", "total_in_period", _safe_csv(report["findings_count"])])
    w.writerow(["findings", "pending_review", _safe_csv(report["findings_pending_review"])])
    if report.get("tester_notes"):
        w.writerow(["notes", "tester_notes", _safe_csv(report["tester_notes"])])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


# ---- P5-10: Online Backup & Staged Integrity Verification ----


def create_verified_backup(
    settings: Settings, *, include_attachments: bool = True
) -> dict[str, Any]:
    """Create online SQLite backup zip with SHA-256 manifest (never touches live DB)."""
    settings.ensure_directories()
    db_path = settings.resolved_data_dir / "testpilot.db"
    if not db_path.exists():
        raise ValidationError("Database file not found for backup.")

    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    zip_path = settings.backups_dir / f"testpilot_backup_{stamp}.zip"
    tmp_db = settings.backups_dir / f".tmp_backup_{stamp}.db"
    try:
        src = sqlite3.connect(str(db_path))
        dst = sqlite3.connect(str(tmp_db))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()

        manifest: dict[str, str] = {"testpilot.db": _sha256_file(tmp_db)}
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(tmp_db, arcname="testpilot.db")
            if include_attachments and settings.attachments_dir.exists():
                for fp in sorted(settings.attachments_dir.rglob("*")):
                    if fp.is_file():
                        rel = f"attachments/{fp.relative_to(settings.attachments_dir).as_posix()}"
                        manifest[rel] = _sha256_file(fp)
                        zf.write(fp, arcname=rel)
            zf.writestr("manifest.json", json.dumps(manifest, indent=2, sort_keys=True))
    finally:
        if tmp_db.exists():
            tmp_db.unlink()

    return {
        "backup_path": str(zip_path),
        "file_count": len(manifest),
        "manifest_sha256": hashlib.sha256(
            json.dumps(manifest, sort_keys=True).encode()
        ).hexdigest(),
    }


_MAX_BACKUP_FILES = 5000
_MAX_BACKUP_UNCOMPRESSED_BYTES = 250 * 1024 * 1024  # 250 MB


def verify_backup_staged(backup_zip_path: Path, staged_dir: Path) -> dict[str, Any]:
    """Extract backup to disposable staged directory with strict zip-slip & zip-bomb guards."""
    if not backup_zip_path.exists():
        raise ValidationError("Backup archive does not exist.")
    staged_dir.mkdir(parents=True, exist_ok=True)
    base_resolved = staged_dir.resolve()

    with zipfile.ZipFile(backup_zip_path, "r") as zf:
        infos = zf.infolist()
        if len(infos) > _MAX_BACKUP_FILES:
            raise ValidationError(
                f"Backup archive exceeds maximum file count ({_MAX_BACKUP_FILES})."
            )
        total_written = 0
        for info in infos:
            member = info.filename
            if member.startswith(("/", "\\")) or "\\" in member or "\x00" in member:
                raise ValidationError(f"Unsafe path in backup archive: {member}")
            target = (base_resolved / member).resolve()
            try:
                target.relative_to(base_resolved)
            except ValueError as exc:
                raise ValidationError(f"Unsafe path in backup archive: {member}") from exc
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, target.open("wb") as dst:
                while True:
                    chunk = src.read(65536)
                    if not chunk:
                        break
                    total_written += len(chunk)
                    if total_written > _MAX_BACKUP_UNCOMPRESSED_BYTES:
                        raise ValidationError(
                            "Backup archive exceeds maximum safe uncompressed size limit."
                        )
                    dst.write(chunk)

    manifest_path = base_resolved / "manifest.json"
    if not manifest_path.exists():
        raise ValidationError("Backup archive missing manifest.json.")
    manifest: dict[str, str] = json.loads(manifest_path.read_text(encoding="utf-8"))

    mismatches: list[str] = []
    for rel, expected_sha in manifest.items():
        fp = base_resolved / rel
        if not fp.exists() or _sha256_file(fp) != expected_sha:
            mismatches.append(rel)
    if mismatches:
        raise ValidationError(f"Backup hash verification failed for: {', '.join(mismatches)}")

    db_file = base_resolved / "testpilot.db"
    conn = sqlite3.connect(str(db_file))
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        conn.close()

    if integrity != "ok":
        raise ValidationError(f"SQLite integrity check failed: {integrity}")

    return {
        "verified": True,
        "integrity_check": integrity,
        "files_verified": len(manifest),
        "staged_dir": str(base_resolved),
    }


def list_runs_with_metrics(session: Session, project_id: str) -> list[dict[str, Any]]:
    get_project_or_404(session, project_id)
    runs = list(
        session.execute(
            select(Run)
            .where(Run.project_id == project_id)
            .order_by(Run.created_at.desc())
            .limit(50)
        )
        .scalars()
        .all()
    )
    out = []
    for r in runs:
        latest = _latest_run_cases(session, r.id)
        out.append(
            {
                "id": r.id,
                "name": r.name,
                "mode": r.mode,
                "state": r.state,
                "metrics": compute_run_metrics(latest),
                "cases": [
                    {
                        "id": rc.id,
                        "display_id": rc.snapshot_json.get("display_id", ""),
                        "title": rc.snapshot_json.get("title", ""),
                        "attempt_no": rc.attempt_no,
                        "status": rc.status,
                        "standardized_outcome": normalize_outcome(rc.status).value,
                        "is_product_defect": is_product_defect_outcome(rc.status),
                        "outcome_meaning": OUTCOME_DESCRIPTIONS[normalize_outcome(rc.status)],
                        "actual_result": rc.actual_result,
                        "reason": rc.reason,
                    }
                    for rc in latest
                ],
                "created_at": r.created_at.isoformat(),
            }
        )
    return out


def log_workspace_event(session: Session, project_id: str, event_type: str, obj_id: str) -> None:
    record_audit_event(
        session,
        project_id=project_id,
        event_type=event_type,
        object_type="workspace",
        object_id=obj_id,
    )


# ---- Pilot Comparison Dashboard ----


def record_pilot_comparison(
    session: Session,
    project_id: str,
    *,
    module_name: str,
    manual_minutes: int,
    assisted_minutes: int,
    confirmed_defects: int = 0,
    false_positives: int = 0,
    defects_missed: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    get_project_or_404(session, project_id)
    entry = PilotComparisonEntry(
        project_id=project_id,
        module_name=module_name.strip()[:200] or "Unnamed Module",
        manual_minutes=max(0, manual_minutes),
        assisted_minutes=max(0, assisted_minutes),
        confirmed_defects=max(0, confirmed_defects),
        false_positives=max(0, false_positives),
        defects_missed=max(0, defects_missed),
        notes=notes.strip(),
    )
    session.add(entry)
    session.commit()
    session.refresh(entry)
    return {
        "id": entry.id,
        "module_name": entry.module_name,
        "manual_minutes": entry.manual_minutes,
        "assisted_minutes": entry.assisted_minutes,
        "time_saved_minutes": entry.manual_minutes - entry.assisted_minutes,
        "confirmed_defects": entry.confirmed_defects,
        "false_positives": entry.false_positives,
        "defects_missed": entry.defects_missed,
        "notes": entry.notes,
        "created_at": entry.created_at.isoformat(),
    }


def get_pilot_comparison_dashboard(session: Session, project_id: str) -> dict[str, Any]:
    get_project_or_404(session, project_id)
    entries = list(
        session.execute(
            select(PilotComparisonEntry)
            .where(PilotComparisonEntry.project_id == project_id)
            .order_by(PilotComparisonEntry.created_at.desc())
        )
        .scalars()
        .all()
    )
    findings = list(
        session.execute(select(Finding).where(Finding.project_id == project_id)).scalars().all()
    )
    total_manual = sum(e.manual_minutes for e in entries)
    total_assisted = sum(e.assisted_minutes for e in entries)
    time_saved = total_manual - total_assisted
    time_saved_pct = round(time_saved / total_manual * 100.0, 1) if total_manual > 0 else None
    requiring_review = sum(
        1 for f in findings if f.status in {"NEW", "NEEDS_REVIEW", "NEEDS_CLARIFICATION"}
    )
    live_confirmed = sum(1 for f in findings if f.status == "CONFIRMED")
    live_fp = sum(1 for f in findings if f.status == "FALSE_POSITIVE")
    return {
        "sessions_count": len(entries),
        "totals": {
            "manual_minutes": total_manual,
            "assisted_minutes": total_assisted,
            "time_saved_minutes": time_saved,
            "time_saved_pct": time_saved_pct,
            "confirmed_defects": sum(e.confirmed_defects for e in entries),
            "false_positives": sum(e.false_positives for e in entries),
            "defects_missed": sum(e.defects_missed for e in entries),
            "findings_requiring_review": requiring_review,
            "live_findings_confirmed": live_confirmed,
            "live_findings_false_positive": live_fp,
        },
        "entries": [
            {
                "id": e.id,
                "module_name": e.module_name,
                "manual_minutes": e.manual_minutes,
                "assisted_minutes": e.assisted_minutes,
                "time_saved_minutes": e.manual_minutes - e.assisted_minutes,
                "confirmed_defects": e.confirmed_defects,
                "false_positives": e.false_positives,
                "defects_missed": e.defects_missed,
                "notes": e.notes,
                "created_at": e.created_at.isoformat(),
            }
            for e in entries
        ],
    }
