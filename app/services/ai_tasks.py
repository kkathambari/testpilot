"""AI task execution handlers invoked by the durable job worker (FR-103, 104, 106, 108)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.orchestrator import invoke_structured_with_retry
from app.ai.prompts import (
    ANALYZE_SYSTEM_PROMPT,
    BUG_DRAFT_SYSTEM_PROMPT,
    GENERATE_CASES_SYSTEM_PROMPT,
    MENTOR_SYSTEM_PROMPT,
)
from app.ai.provider import AIProvider
from app.ai.schemas import (
    AnalysisOutput,
    BugDraftOutput,
    MentorAnswerOutput,
    TestCaseGenerationOutput,
)
from app.db.models import (
    Bug,
    CaseRevision,
    ChatMessage,
    ChatSession,
    Requirement,
    RequirementRevision,
    SourceDocument,
    TestCase,
)
from app.db.repositories import get_scoped_or_404
from app.domain.enums import CaseType, ValidationError
from app.policy.redaction import redact_text, wrap_untrusted_content
from app.services.bugs import create_bug
from app.services.cases import create_case


def run_analyze_task(
    session: Session,
    provider: AIProvider,
    *,
    project_id: str,
    job_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    source_ids: list[str] = list(payload.get("source_ids") or [])
    revision_ids: list[str] = list(payload.get("revision_ids") or [])
    focus: str = str(payload.get("focus") or "").strip()
    max_items: int = min(max(int(payload.get("max_items") or 10), 1), 25)
    model_override: str | None = payload.get("model")

    blocks: list[str] = []
    allowed_source_ids: set[str] = set()
    for sid in source_ids:
        doc = get_scoped_or_404(session, SourceDocument, project_id, sid, "Source document")
        allowed_source_ids.add(doc.id)
        blocks.append(
            f"source_id={doc.id} filename={doc.filename} rev={doc.revision_no}\n"
            + wrap_untrusted_content(f"source:{doc.id}", doc.extracted_text[:12000])
        )
    for rid in revision_ids:
        rev = get_scoped_or_404(
            session, RequirementRevision, project_id, rid, "Requirement revision"
        )
        req = session.get(Requirement, rev.requirement_id)
        label = req.display_id if req else rev.id
        allowed_source_ids.add(label)
        blocks.append(
            f"requirement_id={label} rev={rev.revision_no}\n"
            + wrap_untrusted_content(f"req:{label}", rev.content[:6000])
        )

    if not blocks:
        raise ValidationError(
            "Select at least one source document or requirement revision to analyze."
        )

    user_prompt = (
        f"FOCUS: {redact_text(focus) if focus else 'General QA requirement analysis'}\n"
        f"MAX_ITEMS={max_items}\n"
        f"ALLOWED_SOURCE_IDS: {', '.join(sorted(allowed_source_ids))}\n\n" + "\n\n".join(blocks)
    )

    result, resp = invoke_structured_with_retry(
        session,
        provider,
        project_id=project_id,
        job_id=job_id,
        task="analyze",
        system_prompt=ANALYZE_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        schema_cls=AnalysisOutput,
        source_refs=sorted(allowed_source_ids),
        model_override=model_override,
    )

    # Filter out any hallucinated citations not in the supplied context (Section 9.1).
    cited_valid = [s for s in result.cited_source_ids if s in allowed_source_ids]
    hallucinated = [s for s in result.cited_source_ids if s not in allowed_source_ids]
    out = result.model_dump()
    out["cited_source_ids"] = cited_valid
    if hallucinated:
        out["validation_warnings"] = [
            f"Ignored unverified source citation(s): {', '.join(hallucinated)}"
        ]
    out["model_tag"] = resp.model_tag
    return out


def run_generate_cases_task(
    session: Session,
    provider: AIProvider,
    *,
    project_id: str,
    job_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    req_rev_ids: list[str] = list(payload.get("requirement_revision_ids") or [])
    raw_types: list[str] = list(
        payload.get("types") or [CaseType.POSITIVE.value, CaseType.NEGATIVE.value]
    )
    max_cases: int = min(max(int(payload.get("max_cases") or 5), 1), 10)
    instructions: str = str(payload.get("instructions") or "").strip()
    model_override: str | None = payload.get("model")

    valid_types = [t for t in raw_types if t in {ct.value for ct in CaseType}]
    if not valid_types:
        valid_types = [CaseType.POSITIVE.value]

    display_to_rev: dict[str, tuple[RequirementRevision, Requirement]] = {}
    context_blocks: list[str] = []
    module_id: str | None = None
    for rid in req_rev_ids:
        rev = get_scoped_or_404(
            session, RequirementRevision, project_id, rid, "Requirement revision"
        )
        req = session.get(Requirement, rev.requirement_id)
        if req is None:
            continue
        if module_id is None and req.module_id is not None:
            module_id = req.module_id
        display_to_rev[req.display_id] = (rev, req)
        context_blocks.append(
            f"REQUIREMENT {req.display_id} (REQ_REV={rev.revision_no}) — {req.title}\n"
            + wrap_untrusted_content(f"req:{req.display_id}", rev.content[:4000])
        )

    if not context_blocks:
        raise ValidationError(
            "Select at least one requirement revision before generating test cases."
        )

    first_rev_no = next(iter(display_to_rev.values()))[0].revision_no
    user_prompt = (
        f"MAX_CASES={max_cases}\n"
        f"REQ_REV={first_rev_no}\n"
        f"REQUESTED_TYPES: {', '.join(valid_types)}\n"
        f"AVAILABLE_REQUIREMENT_IDS: {', '.join(sorted(display_to_rev.keys()))}\n"
        f"EXTRA_INSTRUCTIONS: {redact_text(instructions) if instructions else 'None'}\n\n"
        + "\n\n".join(context_blocks)
    )

    result, resp = invoke_structured_with_retry(
        session,
        provider,
        project_id=project_id,
        job_id=job_id,
        task="generate_cases",
        system_prompt=GENERATE_CASES_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        schema_cls=TestCaseGenerationOutput,
        source_refs=sorted(display_to_rev.keys()),
        model_override=model_override,
    )

    from app.ai.consistency import check_case_consistency

    created_case_ids: list[str] = []
    created_display_ids: list[str] = []
    warnings: list[str] = []
    dup_warnings: dict[str, list[dict[str, Any]]] = {}
    consistency_summary: dict[str, dict[str, Any]] = {}

    for draft in result.cases[:max_cases]:
        valid_req_rev_ids: list[str] = []
        valid_req_display_ids: list[str] = []
        invalid_refs: list[str] = []
        for ref in draft.requirement_refs:
            ref_clean = ref.strip()
            mapped_pair = display_to_rev.get(ref_clean)
            if mapped_pair is not None:
                valid_req_rev_ids.append(mapped_pair[0].id)
                valid_req_display_ids.append(mapped_pair[1].display_id)
            elif ref_clean:
                invalid_refs.append(ref_clean)

        questions = list(draft.unanswered_questions)
        if invalid_refs:
            warnings.append(
                f"Rejected unverified/cross-project requirement ref(s) {invalid_refs} on '{draft.title}'."
            )
            questions.append(
                f"Unverified requirement ref(s) rejected: {', '.join(invalid_refs)}."
            )

        # Strict traceability enforcement (Phase 1B Task 1):
        # Non-exploratory cases MUST map to at least one valid project-scoped requirement.
        if not draft.is_exploratory and not valid_req_rev_ids:
            raise ValidationError(
                f"Generated requirement-derived case '{draft.title}' has no valid project-scoped "
                "requirement reference.",
                code="missing_requirement_traceability",
            )

        # Post-generation requirement-consistency / contradiction check (Phase 1B Task 3)
        primary_req_id = valid_req_display_ids[0] if valid_req_display_ids else "EXPLORATORY"
        primary_req_text = (
            display_to_rev[primary_req_id][0].content if primary_req_id in display_to_rev else ""
        )
        consistency = (
            check_case_consistency(
                draft.model_dump(mode="json"),
                requirement_id=primary_req_id,
                requirement_text=primary_req_text,
            )
            if primary_req_text
            else None
        )
        consistency_status = consistency.status if consistency else "OK"
        consistency_issues = [i.to_dict() for i in consistency.issues] if consistency else []
        for issue in consistency_issues:
            warnings.append(f"[{issue['severity']}] {draft.title}: {issue['message']}")
            questions.append(
                f"[{issue['severity']}] {issue['message']} (Conflict: {issue['conflicting_requirement']})"
            )

        tc, _rev, dups = create_case(
            session,
            project_id,
            title=draft.title,
            case_type=draft.type.value,
            priority=draft.priority.value,
            preconditions=draft.preconditions,
            steps=[step.model_dump() for step in draft.steps],
            expected_summary=draft.expected_summary,
            module_id=module_id,
            requirement_revision_ids=valid_req_rev_ids,
            provenance={
                "origin": "ai_exploratory_draft" if draft.is_exploratory else "ai_draft",
                "job_id": job_id,
                "model_tag": resp.model_tag,
                "source_requirement_ids": sorted(display_to_rev.keys()),
                "requirement_revision": draft.requirement_revision or first_rev_no,
                "is_exploratory": draft.is_exploratory,
                "test_objective": draft.test_objective,
                "test_technique": draft.test_technique,
                "input_data": draft.input_data,
                "confirmed_facts": draft.confirmed_facts,
                "consistency_status": consistency_status,
                "consistency_issues": consistency_issues,
                "rejected_requirement_refs": invalid_refs,
            },
            assumptions=draft.assumptions,
            questions=questions,
            as_draft=True,
            auto_commit=False,
        )
        created_case_ids.append(tc.id)
        created_display_ids.append(tc.display_id)
        if dups:
            dup_warnings[tc.display_id] = dups
        if consistency and consistency.issues:
            consistency_summary[tc.display_id] = consistency.to_dict()

    from app.ai.prompts import PROMPT_VERSION

    returned_count = len(created_case_ids)
    failed_count = max(0, max_cases - returned_count)
    batch_status = "complete" if returned_count >= max_cases else "incomplete"
    if failed_count > 0:
        warnings.append(
            f"Incomplete batch: returned {returned_count} of {max_cases} requested case(s); "
            f"{failed_count} not generated."
        )

    session.commit()
    return {
        "draft_case_ids": created_case_ids,
        "draft_display_ids": created_display_ids,
        "count": returned_count,
        "requested_count": max_cases,
        "returned_count": returned_count,
        "failed_count": failed_count,
        "batch_status": batch_status,
        "prompt_version": PROMPT_VERSION,
        "experimental": True,
        "coverage_notes": result.coverage_notes,
        "validation_warnings": warnings,
        "consistency_flags": consistency_summary,
        "duplicate_warnings": dup_warnings,
        "model_tag": resp.model_tag,
    }


def run_bug_draft_task(
    session: Session,
    provider: AIProvider,
    *,
    project_id: str,
    job_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    notes = str(payload.get("notes") or "").strip()
    expected = str(payload.get("expected") or "").strip()
    actual = str(payload.get("actual") or "").strip()
    environment_label = str(payload.get("environment_label") or "").strip()
    build_label = str(payload.get("build_label") or "").strip()
    case_id: str | None = payload.get("case_id")
    model_override: str | None = payload.get("model")

    case_context = "None"
    source_refs: list[str] = []
    module_id: str | None = None
    if case_id:
        tc = get_scoped_or_404(session, TestCase, project_id, case_id, "Test case")
        rev = session.get(CaseRevision, tc.current_revision_id) if tc.current_revision_id else None
        module_id = tc.module_id
        source_refs.append(tc.display_id)
        if rev:
            steps_txt = "\n".join(
                f"{i}. {s.get('action', '')} -> {s.get('expected', '')}"
                for i, s in enumerate(rev.steps_json, 1)
            )
            case_context = wrap_untrusted_content(
                f"case:{tc.display_id}",
                f"{tc.display_id}: {rev.title}\nPreconditions: {'; '.join(rev.preconditions_json)}\n{steps_txt}",
            )

    if not notes and not actual and not case_id:
        raise ValidationError(
            "Provide tester notes, actual behavior, or a linked test case to draft a bug."
        )

    user_prompt = (
        f"ENVIRONMENT: {redact_text(environment_label) if environment_label else '(missing)'}\n"
        f"BUILD: {redact_text(build_label) if build_label else '(missing)'}\n"
        f"EXPECTED_BEHAVIOR: {redact_text(expected) if expected else '(missing)'}\n"
        f"ACTUAL_BEHAVIOR: {redact_text(actual) if actual else '(missing)'}\n"
        f"TESTER_NOTES:\n{wrap_untrusted_content('tester_notes', notes or '(none)')}\n"
        f"LINKED_CASE:\n{case_context}"
    )

    result, resp = invoke_structured_with_retry(
        session,
        provider,
        project_id=project_id,
        job_id=job_id,
        task="draft_bug",
        system_prompt=BUG_DRAFT_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        schema_cls=BugDraftOutput,
        source_refs=source_refs,
        model_override=model_override,
    )

    # Guarantee missing actual behavior stays explicitly unknown (FR-106).
    final_actual = actual if actual else "Unknown (not provided by tester)"
    bug = create_bug(
        session,
        project_id,
        title=result.title,
        description=result.description,
        preconditions=result.preconditions,
        steps=result.steps,
        expected=expected or result.expected,
        actual=final_actual,
        environment_label=environment_label,
        build_label=build_label,
        severity=result.severity.value,
        severity_rationale=result.severity_rationale,
        priority=result.priority.value,
        priority_rationale=result.priority_rationale,
        reproducibility=result.reproducibility.value,
        suspected_cause=(
            f"[Unverified hypothesis] {result.suspected_cause_hypothesis}"
            if result.suspected_cause_hypothesis.strip()
            else ""
        ),
        module_id=module_id,
        related_case_id=case_id,
        status="Draft",
        provenance={"origin": "ai_draft", "job_id": job_id, "model_tag": resp.model_tag},
        auto_commit=True,
    )
    return {
        "bug_id": bug.id,
        "display_id": bug.display_id,
        "missing_fields": bug.missing_fields_json,
        "model_tag": resp.model_tag,
    }


def run_mentor_answer_task(
    session: Session,
    provider: AIProvider,
    *,
    project_id: str,
    job_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    session_id = str(payload.get("session_id") or "")
    question = str(payload.get("question") or "").strip()
    model_override: str | None = payload.get("model")

    chat_session = get_scoped_or_404(session, ChatSession, project_id, session_id, "Chat session")
    if not question:
        raise ValidationError("Question cannot be empty.")

    # Project-scoped context retrieval (never crosses projects; FR-108).
    reqs = session.execute(
        select(Requirement, RequirementRevision)
        .join(RequirementRevision, RequirementRevision.id == Requirement.current_revision_id)
        .where(Requirement.project_id == project_id, Requirement.archived_at.is_(None))
        .order_by(Requirement.updated_at.desc())
        .limit(10)
    ).all()
    cases = session.execute(
        select(TestCase, CaseRevision)
        .join(CaseRevision, CaseRevision.id == TestCase.current_revision_id)
        .where(TestCase.project_id == project_id, TestCase.archived_at.is_(None))
        .order_by(TestCase.updated_at.desc())
        .limit(12)
    ).all()
    bugs = (
        session.execute(
            select(Bug)
            .where(Bug.project_id == project_id, Bug.archived_at.is_(None))
            .order_by(Bug.updated_at.desc())
            .limit(8)
        )
        .scalars()
        .all()
    )

    allowed_ids: set[str] = set()
    lines: list[str] = []
    for req, rev in reqs:
        allowed_ids.add(req.display_id)
        lines.append(f"{req.display_id}: {req.title} — {rev.content[:220]}")
    for tc, case_rev in cases:
        allowed_ids.add(tc.display_id)
        lines.append(f"{tc.display_id} [{tc.lifecycle}/{case_rev.case_type}]: {case_rev.title}")
    for bug in bugs:
        allowed_ids.add(bug.display_id)
        lines.append(f"{bug.display_id} [{bug.status}/{bug.severity}]: {bug.title}")

    context_text = (
        "\n".join(lines)
        if lines
        else "(Project currently has no saved requirements, cases, or bugs.)"
    )
    user_prompt = (
        f"ALLOWED_REFERENCE_IDS: {', '.join(sorted(allowed_ids)) or 'NONE'}\n"
        f"TESTER_QUESTION:\n{wrap_untrusted_content('question', question)}\n\n"
        f"PROJECT_CONTEXT:\n{wrap_untrusted_content('project_context', context_text)}"
    )

    result, resp = invoke_structured_with_retry(
        session,
        provider,
        project_id=project_id,
        job_id=job_id,
        task="mentor_answer",
        system_prompt=MENTOR_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        schema_cls=MentorAnswerOutput,
        source_refs=sorted(allowed_ids),
        model_override=model_override,
    )

    valid_refs = [ref for ref in result.referenced_ids if ref in allowed_ids]
    assistant_msg = ChatMessage(
        project_id=project_id,
        session_id=chat_session.id,
        role="assistant",
        redacted_content=redact_text(result.answer),
        source_refs_json=valid_refs,
        assumptions_json=result.assumptions,
        metadata_json={
            "suggested_next_steps": result.suggested_next_steps,
            "model_tag": resp.model_tag,
            "job_id": job_id,
        },
    )
    session.add(assistant_msg)
    session.commit()
    session.refresh(assistant_msg)
    return {
        "message_id": assistant_msg.id,
        "answer": assistant_msg.redacted_content,
        "referenced_ids": valid_refs,
        "assumptions": result.assumptions,
        "suggested_next_steps": result.suggested_next_steps,
        "model_tag": resp.model_tag,
    }
