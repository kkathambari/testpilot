"""Test case lifecycle, immutable revisions, approval/discard, and duplicate detection (FR-104, FR-105)."""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import (
    CaseRequirement,
    CaseRevision,
    Module,
    Requirement,
    RequirementRevision,
    TestCase,
)
from app.db.repositories import (
    get_project_or_404,
    get_scoped_or_404,
    next_display_id,
    record_audit_event,
)
from app.domain.enums import (
    CaseLifecycle,
    CaseType,
    ConflictError,
    Priority,
    ReviewStatus,
    ValidationError,
)
from app.domain.time_utils import utc_now

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_NUM_RE = re.compile(r"\b\d+(?:\.\d+)?\b")

# Opposing semantic polarity pairs — two cases holding opposite poles are distinct scenarios.
_OPPOSING_TOKEN_PAIRS: tuple[tuple[str, str], ...] = (
    ("valid", "invalid"),
    ("short", "long"),
    ("min", "max"),
    ("minimum", "maximum"),
    ("below", "above"),
    ("under", "over"),
    ("positive", "negative"),
    ("empty", "zero"),
    ("active", "expired"),
    ("unique", "duplicate"),
    ("registered", "unregistered"),
    ("registered", "nonexistent"),
    ("succeed", "fail"),
    ("success", "error"),
    ("allow", "reject"),
    ("enable", "disable"),
)


def _norm_tokens(text: str) -> set[str]:
    return set(_TOKEN_RE.findall(text.lower()))


def _boundary_numbers(text: str) -> set[str]:
    return set(_NUM_RE.findall(text))


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 0.0
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def _infer_polarity(case_type: str, title: str, expected: str) -> str:
    t = case_type.lower().strip()
    if t == "positive":
        return "positive"
    if t == "negative":
        return "negative"
    combined = f"{title} {expected}".lower()
    neg_hits = len(
        re.findall(
            r"\b(invalid|fail|error|reject|expired|missing|empty|wrong|incorrect|denied|short)\b",
            combined,
        )
    )
    pos_hits = len(re.findall(r"\b(valid|succeed|success|accept|confirmed|logged in)\b", combined))
    if neg_hits > pos_hits:
        return "negative"
    if pos_hits > neg_hits:
        return "positive"
    return "neutral"


def _has_opposing_terms(tokens_a: set[str], tokens_b: set[str]) -> bool:
    for left, right in _OPPOSING_TOKEN_PAIRS:
        if (left in tokens_a and right in tokens_b) or (right in tokens_a and left in tokens_b):
            # Ignore when both cases contain both sides identically
            if not (left in tokens_a and right in tokens_a) and not (
                left in tokens_b and right in tokens_b
            ):
                return True
    return False


def compute_case_similarity(
    *,
    title_a: str,
    title_b: str,
    case_type_a: str = "",
    case_type_b: str = "",
    objective_a: str = "",
    objective_b: str = "",
    preconditions_a: list[str] | None = None,
    preconditions_b: list[str] | None = None,
    inputs_a: str = "",
    inputs_b: str = "",
    expected_a: str = "",
    expected_b: str = "",
) -> float:
    """Polarity- and boundary-aware multi-field duplicate similarity score in [0.0, 1.0]."""
    tok_title_a = _norm_tokens(f"{title_a} {objective_a}")
    tok_title_b = _norm_tokens(f"{title_b} {objective_b}")
    if not tok_title_a or not tok_title_b:
        return 0.0

    # Hard polarity veto: opposite positive/negative or valid/invalid/short/long tests are DISTINCT.
    pol_a = _infer_polarity(case_type_a, title_a, expected_a)
    pol_b = _infer_polarity(case_type_b, title_b, expected_b)
    if (pol_a == "positive" and pol_b == "negative") or (
        pol_a == "negative" and pol_b == "positive"
    ):
        return 0.0
    if _has_opposing_terms(tok_title_a, tok_title_b):
        return 0.0

    # Distinct explicit boundary values (e.g., 7 chars vs 65 chars, 8 vs 64, 15m vs 16m)
    nums_a = _boundary_numbers(f"{title_a} {inputs_a}")
    nums_b = _boundary_numbers(f"{title_b} {inputs_b}")
    if nums_a and nums_b and nums_a.isdisjoint(nums_b):
        return 0.0

    # Weighted multi-field similarity
    title_sim = max(
        SequenceMatcher(None, title_a.strip().lower(), title_b.strip().lower()).ratio(),
        _jaccard(tok_title_a, tok_title_b),
    )
    tok_in_a = _norm_tokens(inputs_a)
    tok_in_b = _norm_tokens(inputs_b)
    input_sim = _jaccard(tok_in_a, tok_in_b) if (tok_in_a or tok_in_b) else title_sim

    tok_exp_a = _norm_tokens(expected_a)
    tok_exp_b = _norm_tokens(expected_b)
    exp_sim = _jaccard(tok_exp_a, tok_exp_b) if (tok_exp_a or tok_exp_b) else title_sim

    tok_pre_a = _norm_tokens(" ".join(preconditions_a or []))
    tok_pre_b = _norm_tokens(" ".join(preconditions_b or []))
    pre_sim = _jaccard(tok_pre_a, tok_pre_b) if (tok_pre_a or tok_pre_b) else 1.0

    type_match = (
        1.0
        if (case_type_a and case_type_b and case_type_a == case_type_b)
        else (0.5 if not case_type_a or not case_type_b else 0.0)
    )

    score = (
        0.30 * title_sim + 0.25 * input_sim + 0.25 * exp_sim + 0.10 * pre_sim + 0.10 * type_match
    )
    # Same-polarity, non-conflicting-boundary near-exact title remains a duplicate candidate
    # even when the tester enters brief placeholder steps.
    if title_sim >= 0.90:
        score = max(score, 0.85 * title_sim)
    return round(min(1.0, max(0.0, score)), 4)


def _extract_inputs_text(steps: list[dict[str, Any]] | None) -> str:
    if not steps:
        return ""
    parts: list[str] = []
    for s in steps:
        parts.append(str(s.get("action") or ""))
        if s.get("data_ref"):
            parts.append(str(s["data_ref"]))
    return " ".join(parts)


def find_duplicate_candidates(
    session: Session,
    project_id: str,
    title: str,
    *,
    exclude_case_id: str | None = None,
    threshold: float = 0.68,
    case_type: str = "",
    test_objective: str = "",
    preconditions: list[str] | None = None,
    steps: list[dict[str, Any]] | None = None,
    expected_summary: str = "",
) -> list[dict[str, Any]]:
    """Return likely duplicate cases using polarity-, boundary-, and field-aware scoring (Phase 1B)."""
    if not title.strip():
        return []
    rows = session.execute(
        select(TestCase, CaseRevision)
        .join(CaseRevision, CaseRevision.id == TestCase.current_revision_id)
        .where(
            TestCase.project_id == project_id,
            TestCase.archived_at.is_(None),
            TestCase.lifecycle != CaseLifecycle.ARCHIVED.value,
        )
    ).all()

    inputs_a = _extract_inputs_text(steps)
    candidates: list[dict[str, Any]] = []
    for tc, rev in rows:
        if exclude_case_id and tc.id == exclude_case_id:
            continue
        score = compute_case_similarity(
            title_a=title,
            title_b=rev.title,
            case_type_a=case_type,
            case_type_b=rev.case_type,
            objective_a=test_objective,
            objective_b=str(rev.provenance_json.get("test_objective") or ""),
            preconditions_a=preconditions,
            preconditions_b=rev.preconditions_json,
            inputs_a=inputs_a,
            inputs_b=_extract_inputs_text(rev.steps_json),
            expected_a=expected_summary,
            expected_b=rev.expected_summary,
        )
        if score >= threshold:
            candidates.append(
                {
                    "case_id": tc.id,
                    "display_id": tc.display_id,
                    "title": rev.title,
                    "case_type": rev.case_type,
                    "lifecycle": tc.lifecycle,
                    "similarity": round(score, 2),
                }
            )
    candidates.sort(key=lambda item: float(item["similarity"]), reverse=True)
    return candidates[:5]


def _validate_steps(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not steps:
        raise ValidationError("At least one test step is required.")
    normalized: list[dict[str, Any]] = []
    for idx, step in enumerate(steps, start=1):
        action = str(step.get("action", "")).strip()
        expected = str(step.get("expected", "")).strip()
        if not action or not expected:
            raise ValidationError(f"Step {idx} must include both action and expected result.")
        data_ref = step.get("data_ref")
        normalized.append(
            {
                "action": action,
                "data_ref": str(data_ref).strip()
                if data_ref is not None and str(data_ref).strip()
                else None,
                "expected": expected,
            }
        )
    return normalized


def _link_requirements(
    session: Session,
    project_id: str,
    case_revision_id: str,
    requirement_revision_ids: list[str],
) -> None:
    seen: set[str] = set()
    for req_rev_id in requirement_revision_ids:
        if req_rev_id in seen:
            continue
        seen.add(req_rev_id)
        get_scoped_or_404(
            session, RequirementRevision, project_id, req_rev_id, "Requirement revision"
        )
        session.add(
            CaseRequirement(
                case_revision_id=case_revision_id,
                requirement_revision_id=req_rev_id,
                project_id=project_id,
                link_kind="verifies",
            )
        )


def create_case(
    session: Session,
    project_id: str,
    *,
    title: str,
    case_type: str = CaseType.POSITIVE.value,
    priority: str = Priority.P2.value,
    preconditions: list[str] | None = None,
    steps: list[dict[str, Any]],
    test_data: dict[str, Any] | None = None,
    expected_summary: str = "",
    module_id: str | None = None,
    tags: list[str] | None = None,
    requirement_revision_ids: list[str] | None = None,
    provenance: dict[str, Any] | None = None,
    assumptions: list[str] | None = None,
    questions: list[str] | None = None,
    confirm_duplicate: bool = False,
    auto_commit: bool = True,
    as_draft: bool = True,
) -> tuple[TestCase, CaseRevision, list[dict[str, Any]]]:
    get_project_or_404(session, project_id)
    clean_title = title.strip()
    if len(clean_title) < 3:
        raise ValidationError("Test case title must be at least 3 characters.")
    norm_steps = _validate_steps(steps)
    if module_id is not None:
        get_scoped_or_404(session, Module, project_id, module_id, "Module")

    dups = find_duplicate_candidates(
        session,
        project_id,
        clean_title,
        case_type=case_type,
        test_objective=str((provenance or {}).get("test_objective") or ""),
        preconditions=preconditions,
        steps=norm_steps,
        expected_summary=expected_summary.strip() or norm_steps[-1]["expected"],
    )
    if dups and not confirm_duplicate and not as_draft:
        raise ConflictError(
            "Likely duplicate test case(s) detected. Review candidates and pass confirm_duplicate=true to proceed."
        )

    display_id = next_display_id(session, project_id, "test_case", "TC")
    lifecycle = CaseLifecycle.DRAFT.value if as_draft else CaseLifecycle.APPROVED.value
    review_status = ReviewStatus.DRAFT.value if as_draft else ReviewStatus.APPROVED.value

    tc = TestCase(
        project_id=project_id,
        module_id=module_id,
        display_id=display_id,
        lifecycle=lifecycle,
        tags_json=[t.strip() for t in (tags or []) if t.strip()],
        version=1,
    )
    session.add(tc)
    session.flush()

    rev = CaseRevision(
        project_id=project_id,
        case_id=tc.id,
        revision_no=1,
        title=clean_title,
        case_type=case_type,
        priority=priority,
        preconditions_json=[p.strip() for p in (preconditions or []) if p.strip()],
        steps_json=norm_steps,
        test_data_json=test_data or {},
        expected_summary=expected_summary.strip() or norm_steps[-1]["expected"],
        provenance_json=provenance or {"origin": "manual"},
        assumptions_json=assumptions or [],
        questions_json=questions or [],
        review_status=review_status,
        approved_at=None if as_draft else utc_now(),
    )
    session.add(rev)
    session.flush()
    tc.current_revision_id = rev.id
    if not as_draft:
        tc.current_approved_revision_id = rev.id

    if requirement_revision_ids:
        _link_requirements(session, project_id, rev.id, requirement_revision_ids)

    record_audit_event(
        session,
        project_id=project_id,
        event_type="case_created",
        object_type="test_case",
        object_id=tc.id,
        details={
            "display_id": display_id,
            "lifecycle": lifecycle,
            "origin": (provenance or {}).get("origin", "manual"),
        },
    )
    if auto_commit:
        session.commit()
        session.refresh(tc)
        session.refresh(rev)
    return tc, rev, dups


def revise_case(
    session: Session,
    project_id: str,
    case_id: str,
    *,
    expected_version: int,
    title: str | None = None,
    case_type: str | None = None,
    priority: str | None = None,
    preconditions: list[str] | None = None,
    steps: list[dict[str, Any]] | None = None,
    test_data: dict[str, Any] | None = None,
    expected_summary: str | None = None,
    module_id: str | None = None,
    tags: list[str] | None = None,
    requirement_revision_ids: list[str] | None = None,
    assumptions: list[str] | None = None,
    questions: list[str] | None = None,
) -> tuple[TestCase, CaseRevision]:
    """Create a new immutable draft revision without overwriting any approved revision (Section 7.1)."""
    tc = get_scoped_or_404(session, TestCase, project_id, case_id, "Test case")
    if tc.version != expected_version:
        raise ConflictError(
            f"Test case was modified (expected version {expected_version}, current {tc.version})."
        )
    current_rev = (
        session.get(CaseRevision, tc.current_revision_id) if tc.current_revision_id else None
    )
    if current_rev is None:
        raise ValidationError("Test case has no current revision.")

    if module_id is not None:
        get_scoped_or_404(session, Module, project_id, module_id, "Module")
        tc.module_id = module_id
    if tags is not None:
        tc.tags_json = [t.strip() for t in tags if t.strip()]

    max_rev = session.execute(
        select(func.max(CaseRevision.revision_no)).where(CaseRevision.case_id == tc.id)
    ).scalar_one_or_none()
    next_rev_no = int(max_rev or 0) + 1
    norm_steps = _validate_steps(steps) if steps is not None else current_rev.steps_json

    new_rev = CaseRevision(
        project_id=project_id,
        case_id=tc.id,
        revision_no=next_rev_no,
        title=title.strip() if title is not None else current_rev.title,
        case_type=case_type if case_type is not None else current_rev.case_type,
        priority=priority if priority is not None else current_rev.priority,
        preconditions_json=preconditions
        if preconditions is not None
        else current_rev.preconditions_json,
        steps_json=norm_steps,
        test_data_json=test_data if test_data is not None else current_rev.test_data_json,
        expected_summary=(
            expected_summary.strip()
            if expected_summary is not None
            else current_rev.expected_summary
        ),
        provenance_json={**current_rev.provenance_json, "revised_from": current_rev.revision_no},
        assumptions_json=assumptions if assumptions is not None else current_rev.assumptions_json,
        questions_json=questions if questions is not None else current_rev.questions_json,
        review_status=ReviewStatus.DRAFT.value,
        approved_at=None,
    )
    session.add(new_rev)
    session.flush()

    if requirement_revision_ids is not None:
        _link_requirements(session, project_id, new_rev.id, requirement_revision_ids)
    else:
        existing_links = (
            session.execute(
                select(CaseRequirement).where(CaseRequirement.case_revision_id == current_rev.id)
            )
            .scalars()
            .all()
        )
        for lnk in existing_links:
            session.add(
                CaseRequirement(
                    case_revision_id=new_rev.id,
                    requirement_revision_id=lnk.requirement_revision_id,
                    project_id=project_id,
                    link_kind=lnk.link_kind,
                )
            )

    tc.current_revision_id = new_rev.id
    if tc.current_approved_revision_id is None:
        tc.lifecycle = CaseLifecycle.DRAFT.value
    tc.version += 1
    tc.updated_at = utc_now()
    record_audit_event(
        session,
        project_id=project_id,
        event_type="case_revised",
        object_type="test_case",
        object_id=tc.id,
        details={"display_id": tc.display_id, "revision_no": next_rev_no},
    )
    session.commit()
    session.refresh(tc)
    session.refresh(new_rev)
    return tc, new_rev


def approve_case(
    session: Session,
    project_id: str,
    case_id: str,
    *,
    expected_version: int,
    confirm_duplicate: bool = False,
) -> tuple[TestCase, CaseRevision]:
    tc = get_scoped_or_404(session, TestCase, project_id, case_id, "Test case")
    if tc.version != expected_version:
        raise ConflictError(
            f"Test case version conflict (expected {expected_version}, current {tc.version})."
        )
    rev = session.get(CaseRevision, tc.current_revision_id) if tc.current_revision_id else None
    if rev is None:
        raise ValidationError("Test case has no revision to approve.")
    if rev.review_status == ReviewStatus.DISCARDED.value:
        raise ValidationError("Cannot approve a discarded revision.")

    dups = find_duplicate_candidates(
        session,
        project_id,
        rev.title,
        exclude_case_id=tc.id,
        case_type=rev.case_type,
        test_objective=str(rev.provenance_json.get("test_objective") or ""),
        preconditions=rev.preconditions_json,
        steps=rev.steps_json,
        expected_summary=rev.expected_summary,
    )
    if dups and not confirm_duplicate:
        raise ConflictError(
            f"Potential duplicate detected ({', '.join(d['display_id'] for d in dups)}). "
            "Confirm duplicate override before approving."
        )

    rev.review_status = ReviewStatus.APPROVED.value
    rev.approved_at = utc_now()
    tc.current_approved_revision_id = rev.id
    tc.lifecycle = CaseLifecycle.APPROVED.value
    tc.archived_at = None
    tc.version += 1
    tc.updated_at = utc_now()
    record_audit_event(
        session,
        project_id=project_id,
        event_type="case_approved",
        object_type="test_case",
        object_id=tc.id,
        details={"display_id": tc.display_id, "revision_no": rev.revision_no},
    )
    session.commit()
    session.refresh(tc)
    session.refresh(rev)
    return tc, rev


def discard_case_draft(
    session: Session,
    project_id: str,
    case_id: str,
    *,
    expected_version: int,
) -> TestCase:
    """Discard a draft revision without modifying any previously approved revision (FR-105)."""
    tc = get_scoped_or_404(session, TestCase, project_id, case_id, "Test case")
    if tc.version != expected_version:
        raise ConflictError(
            f"Test case version conflict (expected {expected_version}, current {tc.version})."
        )
    rev = session.get(CaseRevision, tc.current_revision_id) if tc.current_revision_id else None
    if rev is None:
        raise ValidationError("Test case has no revision to discard.")
    if (
        rev.review_status == ReviewStatus.APPROVED.value
        and tc.current_approved_revision_id == rev.id
    ):
        raise ValidationError("Approved revisions cannot be discarded; archive the case instead.")

    rev.review_status = ReviewStatus.DISCARDED.value
    if tc.current_approved_revision_id is not None:
        # Revert active pointer back to last approved revision
        tc.current_revision_id = tc.current_approved_revision_id
        tc.lifecycle = CaseLifecycle.APPROVED.value
    else:
        tc.lifecycle = CaseLifecycle.ARCHIVED.value
        tc.archived_at = utc_now()

    tc.version += 1
    tc.updated_at = utc_now()
    record_audit_event(
        session,
        project_id=project_id,
        event_type="case_draft_discarded",
        object_type="test_case",
        object_id=tc.id,
        details={"display_id": tc.display_id, "discarded_revision": rev.revision_no},
    )
    session.commit()
    session.refresh(tc)
    return tc


def list_cases(
    session: Session,
    project_id: str,
    *,
    search: str = "",
    module_id: str | None = None,
    case_type: str | None = None,
    priority: str | None = None,
    lifecycle: str | None = None,
    include_archived: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    get_project_or_404(session, project_id)
    base_stmt = (
        select(TestCase, CaseRevision)
        .join(CaseRevision, CaseRevision.id == TestCase.current_revision_id)
        .where(TestCase.project_id == project_id)
    )
    if not include_archived:
        base_stmt = base_stmt.where(TestCase.archived_at.is_(None))
    if module_id:
        base_stmt = base_stmt.where(TestCase.module_id == module_id)
    if case_type:
        base_stmt = base_stmt.where(CaseRevision.case_type == case_type)
    if priority:
        base_stmt = base_stmt.where(CaseRevision.priority == priority)
    if lifecycle:
        base_stmt = base_stmt.where(TestCase.lifecycle == lifecycle)
    if search.strip():
        like = f"%{search.strip()}%"
        base_stmt = base_stmt.where(
            (TestCase.display_id.ilike(like))
            | (CaseRevision.title.ilike(like))
            | (CaseRevision.expected_summary.ilike(like))
        )

    total = int(
        session.execute(select(func.count()).select_from(base_stmt.subquery())).scalar_one()
    )
    rows = session.execute(
        base_stmt.order_by(TestCase.created_at.desc()).limit(limit).offset(offset)
    ).all()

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
            .where(CaseRequirement.case_revision_id.in_(rev_ids))
        ).all()
        for c_rev_id, req_display in links:
            req_map.setdefault(c_rev_id, []).append(req_display)

    items: list[dict[str, Any]] = []
    for tc, rev in rows:
        items.append(serialize_case(tc, rev, sorted(set(req_map.get(rev.id, [])))))
    return items, total


def get_case_revisions(session: Session, project_id: str, case_id: str) -> list[CaseRevision]:
    get_scoped_or_404(session, TestCase, project_id, case_id, "Test case")
    return list(
        session.execute(
            select(CaseRevision)
            .where(CaseRevision.project_id == project_id, CaseRevision.case_id == case_id)
            .order_by(CaseRevision.revision_no.desc())
        )
        .scalars()
        .all()
    )


def get_linked_requirement_display_ids(session: Session, case_revision_id: str) -> list[str]:
    rows = session.execute(
        select(Requirement.display_id)
        .select_from(CaseRequirement)
        .join(
            RequirementRevision, RequirementRevision.id == CaseRequirement.requirement_revision_id
        )
        .join(Requirement, Requirement.id == RequirementRevision.requirement_id)
        .where(CaseRequirement.case_revision_id == case_revision_id)
    ).all()
    return sorted({r[0] for r in rows})


def serialize_case(tc: TestCase, rev: CaseRevision, req_display_ids: list[str]) -> dict[str, Any]:
    return {
        "id": tc.id,
        "project_id": tc.project_id,
        "module_id": tc.module_id,
        "display_id": tc.display_id,
        "owner_label": tc.owner_label,
        "lifecycle": tc.lifecycle,
        "tags": tc.tags_json,
        "version": tc.version,
        "current_revision_id": tc.current_revision_id,
        "current_approved_revision_id": tc.current_approved_revision_id,
        "revision_no": rev.revision_no,
        "review_status": rev.review_status,
        "title": rev.title,
        "case_type": rev.case_type,
        "priority": rev.priority,
        "preconditions": rev.preconditions_json,
        "steps": rev.steps_json,
        "test_data": rev.test_data_json,
        "expected_summary": rev.expected_summary,
        "provenance": rev.provenance_json,
        "assumptions": rev.assumptions_json,
        "questions": rev.questions_json,
        "requirement_ids": req_display_ids,
        "approved_at": rev.approved_at.isoformat() if rev.approved_at else None,
        "archived_at": tc.archived_at.isoformat() if tc.archived_at else None,
        "created_at": tc.created_at.isoformat(),
        "updated_at": tc.updated_at.isoformat(),
    }
