"""Phase 2 domain services: browser sessions, captures, workflows, approvals, runs, and findings."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import (
    BrowserSession,
    Build,
    Environment,
    Finding,
    Observation,
    Workflow,
    WorkflowApproval,
    WorkflowRevision,
    WorkflowRun,
    WorkflowRunStep,
)
from app.db.repositories import (
    get_project_or_404,
    get_scoped_or_404,
    next_display_id,
    record_audit_event,
)
from app.domain.enums import ConflictError, PolicyDeniedError, ValidationError
from app.domain.time_utils import utc_now
from app.evidence.storage import compute_sha256, write_bytes_atomic
from app.runners.browser import capture_page_snapshot, run_workflow_plan
from app.runners.contracts import ActionPlan, export_playwright_python
from app.runners.policy_adapter import (
    compute_plan_hash,
    extract_origin,
    is_url_in_scope,
    validate_browser_environment,
    verify_workflow_approval,
)

VALID_FINDING_STATUSES = frozenset(
    {"NEW", "NEEDS_REVIEW", "CONFIRMED", "REJECTED", "NEEDS_CLARIFICATION", "DUPLICATE"}
)


def start_browser_session(
    session: Session,
    project_id: str,
    *,
    environment_id: str,
    build_id: str | None = None,
    mode: str = "guided_headed",
    viewport_width: int = 1440,
    viewport_height: int = 900,
    scope_confirmed: bool = False,
    approval_note: str = "",
) -> BrowserSession:
    get_project_or_404(session, project_id)
    if not scope_confirmed:
        raise PolicyDeniedError(
            "Explicit scope confirmation is required before starting a browser session."
        )
    env = get_scoped_or_404(session, Environment, project_id, environment_id, "Environment")
    if build_id is not None:
        get_scoped_or_404(session, Build, project_id, build_id, "Build")
    origin = validate_browser_environment(env.kind, env.base_url, env.allowed_paths_json or None)

    # Single active session per project (NFR-03)
    active = session.execute(
        select(BrowserSession).where(
            BrowserSession.project_id == project_id, BrowserSession.state == "active"
        )
    ).scalar_one_or_none()
    if active is not None:
        raise ConflictError(
            f"Browser session '{active.id}' is already active. Stop it before starting a new session."
        )

    bs = BrowserSession(
        project_id=project_id,
        environment_id=env.id,
        build_id=build_id,
        mode=mode,
        state="active",
        scope_origin=origin,
        scope_paths_json=list(env.allowed_paths_json or []),
        viewport_width=max(320, min(2560, viewport_width)),
        viewport_height=max(320, min(2560, viewport_height)),
        approval_note=approval_note.strip(),
        heartbeat_at=utc_now(),
    )
    session.add(bs)
    session.flush()
    record_audit_event(
        session,
        project_id=project_id,
        event_type="browser_session_started",
        object_type="browser_session",
        object_id=bs.id,
        details={"origin": origin, "mode": mode, "env_kind": env.kind},
    )
    session.commit()
    session.refresh(bs)
    return bs


def stop_browser_session(session: Session, project_id: str, session_id: str) -> BrowserSession:
    bs = get_scoped_or_404(session, BrowserSession, project_id, session_id, "Browser session")
    bs.state = "stopped"
    bs.ended_at = utc_now()
    bs.heartbeat_at = utc_now()
    record_audit_event(
        session,
        project_id=project_id,
        event_type="browser_session_stopped",
        object_type="browser_session",
        object_id=bs.id,
    )
    session.commit()
    session.refresh(bs)
    return bs


def _create_finding(
    session: Session,
    project_id: str,
    *,
    observation_id: str | None = None,
    run_id: str | None = None,
    build_id: str | None = None,
    rule_id: str,
    category: str,
    title: str,
    actual: str,
    expected: str | None = None,
    expected_source: str | None = None,
    suspected_severity: str = "Medium",
    confidence_label: str = "observed",
    evidence_key: str | None = None,
) -> Finding:
    display_id = next_display_id(session, project_id, "finding", "FND")
    fnd = Finding(
        project_id=project_id,
        display_id=display_id,
        observation_id=observation_id,
        run_id=run_id,
        build_id=build_id,
        rule_id=rule_id,
        category=category,
        title=title[:255],
        actual=actual,
        expected=expected,
        expected_source=expected_source,
        status="NEW",
        suspected_severity=suspected_severity,
        confidence_label=confidence_label,
        evidence_key=evidence_key,
    )
    session.add(fnd)
    session.flush()
    return fnd


def capture_session_checkpoint(
    session: Session,
    settings: Settings,
    project_id: str,
    session_id: str,
    *,
    url: str,
    headless: bool = True,
) -> dict[str, Any]:
    bs = get_scoped_or_404(session, BrowserSession, project_id, session_id, "Browser session")
    if bs.state != "active":
        raise ConflictError("Browser session is not active.")
    env = get_scoped_or_404(session, Environment, project_id, bs.environment_id, "Environment")
    allowed_origins = list({bs.scope_origin, *[extract_origin(o) for o in (env.allowed_origins_json or [])]})
    if not is_url_in_scope(url, allowed_origins=allowed_origins, allowed_paths=bs.scope_paths_json or None):
        raise PolicyDeniedError(
            "Requested capture URL is outside the approved environment scope.",
            code="out_of_scope_url",
        )

    try:
        inventory, screenshot_bytes, events = capture_page_snapshot(
            url=url,
            allowed_origins=allowed_origins,
            allowed_paths=bs.scope_paths_json or None,
            viewport_width=bs.viewport_width,
            viewport_height=bs.viewport_height,
            timeout_ms=settings.run_step_timeout_seconds * 1000,
            headless=headless,
        )
    except ValueError as exc:
        raise PolicyDeniedError(str(exc), code="out_of_scope_redirect") from exc

    shot_key, shot_sha = write_bytes_atomic(settings.attachments_dir, project_id, "png", screenshot_bytes)
    events_list = [
        {"kind": e.kind, "message": e.message, "route": e.route, "status_code": e.status_code}
        for e in events
    ]
    obs_payload = {
        "inventory": inventory,
        "events": events_list,
    }
    obs = Observation(
        project_id=project_id,
        session_id=bs.id,
        build_id=bs.build_id,
        source="browser",
        route=str(inventory.get("sanitized_url") or url),
        check_key="page_capture",
        observed_value_json=obs_payload,
        viewport=f"{bs.viewport_width}x{bs.viewport_height}",
        screenshot_key=shot_key,
        screenshot_sha256=shot_sha,
    )
    session.add(obs)
    session.flush()

    created_findings: list[Finding] = []
    # Objective observation findings (NOT auto-confirmed bugs — status="NEW"!)
    for ev in events_list:
        if ev["kind"] in {"console_error", "page_error", "network_error", "scope_blocked"}:
            cat = "runner_or_scope" if ev["kind"] == "scope_blocked" else "observed_error"
            created_findings.append(
                _create_finding(
                    session,
                    project_id,
                    observation_id=obs.id,
                    build_id=bs.build_id,
                    rule_id=f"browser.{ev['kind']}",
                    category=cat,
                    title=f"{str(ev['kind']).replace('_', ' ').title()}: {str(ev['message'])[:120]}",
                    actual=f"{ev['message']} at {ev['route']}",
                    expected=None,
                    expected_source=None,
                    suspected_severity="Medium",
                    confidence_label="observed",
                    evidence_key=shot_key,
                )
            )
    broken_imgs = int((inventory.get("counts") or {}).get("broken_images", 0))
    if broken_imgs > 0:
        bad_srcs = [img.get("src", "") for img in (inventory.get("images") or []) if img.get("broken")]
        created_findings.append(
            _create_finding(
                session,
                project_id,
                observation_id=obs.id,
                build_id=bs.build_id,
                rule_id="browser.broken_image",
                category="observed_anomaly",
                title=f"Broken displayed image(s) detected ({broken_imgs})",
                actual=f"Image(s) loaded with naturalWidth=0: {', '.join(bad_srcs)[:300]}",
                expected=None,
                expected_source=None,
                suspected_severity="Medium",
                confidence_label="observed",
                evidence_key=shot_key,
            )
        )

    bs.current_url = str(inventory.get("sanitized_url") or "")
    bs.page_title = str(inventory.get("title") or "")
    bs.heartbeat_at = utc_now()
    session.commit()
    session.refresh(obs)
    return {
        "observation_id": obs.id,
        "route": obs.route,
        "title": bs.page_title,
        "viewport": obs.viewport,
        "screenshot_key": shot_key,
        "screenshot_sha256": shot_sha,
        "inventory": inventory,
        "events": events_list,
        "findings_created": [
            {"id": f.id, "display_id": f.display_id, "title": f.title, "category": f.category}
            for f in created_findings
        ],
    }


def create_workflow(
    session: Session,
    project_id: str,
    *,
    title: str,
    plan_dict: dict[str, Any],
    case_id: str | None = None,
    unresolved_questions: list[str] | None = None,
) -> tuple[Workflow, WorkflowRevision]:
    get_project_or_404(session, project_id)
    try:
        plan = ActionPlan.model_validate({**plan_dict, "name": plan_dict.get("name") or title})
    except PydanticValidationError as exc:
        raise ValidationError(
            "Invalid workflow action plan.",
            field_errors={
                ".".join(str(p) for p in e.get("loc", [])): str(e.get("msg", "Invalid"))
                for e in exc.errors()
            },
        ) from exc
    display_id = next_display_id(session, project_id, "workflow", "WF")
    wf = Workflow(
        project_id=project_id,
        display_id=display_id,
        title=title.strip() or plan.name,
        case_id=case_id,
        version=1,
    )
    session.add(wf)
    session.flush()

    canonical = plan.model_dump(mode="json")
    plan_hash = compute_sha256(str(canonical).encode("utf-8"))
    rev = WorkflowRevision(
        project_id=project_id,
        workflow_id=wf.id,
        revision_no=1,
        steps_json=canonical["steps"],
        canonical_sha256=plan_hash,
        unresolved_questions_json=unresolved_questions or [],
        allow_mutations=plan.allow_mutations,
    )
    session.add(rev)
    session.flush()
    wf.current_revision_id = rev.id
    session.commit()
    session.refresh(wf)
    session.refresh(rev)
    return wf, rev


def revise_workflow(
    session: Session,
    project_id: str,
    workflow_id: str,
    *,
    expected_version: int,
    title: str | None = None,
    plan_dict: dict[str, Any],
    unresolved_questions: list[str] | None = None,
) -> tuple[Workflow, WorkflowRevision]:
    wf = get_scoped_or_404(session, Workflow, project_id, workflow_id, "Workflow")
    if wf.version != expected_version:
        raise ConflictError(f"Workflow version conflict (expected {expected_version}, current {wf.version}).")
    try:
        plan = ActionPlan.model_validate({**plan_dict, "name": plan_dict.get("name") or wf.title})
    except PydanticValidationError as exc:
        raise ValidationError(
            "Invalid workflow action plan.",
            field_errors={
                ".".join(str(p) for p in e.get("loc", [])): str(e.get("msg", "Invalid"))
                for e in exc.errors()
            },
        ) from exc
    if title is not None:
        wf.title = title.strip() or wf.title
    max_rev = session.execute(
        select(func.max(WorkflowRevision.revision_no)).where(WorkflowRevision.workflow_id == wf.id)
    ).scalar_one_or_none()
    next_rev_no = int(max_rev or 0) + 1
    canonical = plan.model_dump(mode="json")
    rev = WorkflowRevision(
        project_id=project_id,
        workflow_id=wf.id,
        revision_no=next_rev_no,
        steps_json=canonical["steps"],
        canonical_sha256=compute_sha256(str(canonical).encode("utf-8")),
        unresolved_questions_json=unresolved_questions or [],
        allow_mutations=plan.allow_mutations,
    )
    session.add(rev)
    session.flush()
    wf.current_revision_id = rev.id
    wf.version += 1
    wf.updated_at = utc_now()
    session.commit()
    session.refresh(wf)
    session.refresh(rev)
    return wf, rev


def approve_workflow_revision(
    session: Session,
    settings: Settings,
    project_id: str,
    workflow_id: str,
    *,
    environment_id: str,
    build_id: str | None = None,
    allow_mutations: bool = False,
    approver_label: str = "tester",
) -> WorkflowApproval:
    wf = get_scoped_or_404(session, Workflow, project_id, workflow_id, "Workflow")
    rev = session.get(WorkflowRevision, wf.current_revision_id) if wf.current_revision_id else None
    if rev is None:
        raise ValidationError("Workflow has no revision to approve.")
    env = get_scoped_or_404(session, Environment, project_id, environment_id, "Environment")
    if build_id is not None:
        get_scoped_or_404(session, Build, project_id, build_id, "Build")
    origin = validate_browser_environment(env.kind, env.base_url, env.allowed_paths_json or None)

    plan = ActionPlan.model_validate(
        {
            "schema_version": 1,
            "adapter": "web",
            "name": wf.title,
            "steps": rev.steps_json,
            "allow_mutations": rev.allow_mutations,
        }
    )
    if plan.has_mutating_steps() and not (allow_mutations and env.allow_mutations):
        raise ValidationError(
            "Workflow contains mutating actions (fill/select/check). "
            "Enable mutations on both the environment and approval."
        )
    plan_hash = compute_plan_hash(plan, scope_origin=origin, env_id=env.id)
    approval = WorkflowApproval(
        project_id=project_id,
        workflow_revision_id=rev.id,
        environment_id=env.id,
        build_id=build_id,
        plan_hash=plan_hash,
        scope_origin=origin,
        allow_mutations=allow_mutations,
        approver_label=approver_label,
        expires_at=utc_now() + timedelta(minutes=settings.approval_ttl_minutes),
    )
    session.add(approval)
    session.flush()
    record_audit_event(
        session,
        project_id=project_id,
        event_type="workflow_approved",
        object_type="workflow",
        object_id=wf.id,
        details={"approval_id": approval.id, "plan_hash": plan_hash, "origin": origin},
    )
    session.commit()
    session.refresh(approval)
    return approval


def execute_approved_workflow(
    session: Session,
    settings: Settings,
    project_id: str,
    workflow_id: str,
    *,
    approval_id: str,
    headless: bool = True,
    secrets: dict[str, str] | None = None,
) -> dict[str, Any]:
    wf = get_scoped_or_404(session, Workflow, project_id, workflow_id, "Workflow")
    approval = get_scoped_or_404(session, WorkflowApproval, project_id, approval_id, "Workflow approval")
    rev = session.get(WorkflowRevision, approval.workflow_revision_id)
    if rev is None or rev.workflow_id != wf.id:
        raise PolicyDeniedError("Approval does not match this workflow.")
    env = get_scoped_or_404(session, Environment, project_id, approval.environment_id, "Environment")
    origin = validate_browser_environment(env.kind, env.base_url, env.allowed_paths_json or None)

    plan = ActionPlan.model_validate(
        {
            "schema_version": 1,
            "adapter": "web",
            "name": wf.title,
            "steps": rev.steps_json,
            "allow_mutations": rev.allow_mutations,
        }
    )
    expected_hash = compute_plan_hash(plan, scope_origin=origin, env_id=env.id)
    verify_workflow_approval(
        expected_plan_hash=expected_hash,
        approval_plan_hash=approval.plan_hash,
        approval_expires_at=approval.expires_at,
        approval_consumed_at=approval.consumed_at,
        plan_requires_mutations=plan.has_mutating_steps(),
        approval_allows_mutations=approval.allow_mutations,
        env_allows_mutations=env.allow_mutations,
    )

    # Consume single-use approval BEFORE launching external actions (Section 2.6 / P2-07).
    approval.consumed_at = utc_now()
    run = WorkflowRun(
        project_id=project_id,
        workflow_revision_id=rev.id,
        approval_id=approval.id,
        environment_id=env.id,
        build_id=approval.build_id,
        state="running",
        outcome="not_run",
        plan_snapshot_json=plan.model_dump(mode="json"),
        started_at=utc_now(),
    )
    session.add(run)
    session.commit()
    session.refresh(run)

    allowed_origins = list({origin, *[extract_origin(o) for o in (env.allowed_origins_json or [])]})
    result = run_workflow_plan(
        plan,
        base_origin=origin,
        allowed_origins=allowed_origins,
        allowed_paths=env.allowed_paths_json or None,
        step_timeout_ms=settings.run_step_timeout_seconds * 1000,
        run_timeout_s=float(settings.run_timeout_seconds),
        headless=headless,
        secrets=secrets,
    )

    saved_steps: list[dict[str, Any]] = []
    failure_shot_key: str | None = None
    for sres in result.step_results:
        shot_key: str | None = None
        if sres.screenshot_bytes:
            shot_key, _ = write_bytes_atomic(
                settings.attachments_dir, project_id, "png", sres.screenshot_bytes
            )
            failure_shot_key = shot_key
        step_row = WorkflowRunStep(
            project_id=project_id,
            run_id=run.id,
            step_index=sres.step_index,
            action=sres.action,
            status=sres.status,
            actual=sres.actual,
            expected=sres.expected,
            error_category=sres.error_category,
            duration_ms=sres.duration_ms,
            screenshot_key=shot_key,
        )
        session.add(step_row)
        saved_steps.append(
            {
                "step_index": sres.step_index,
                "action": sres.action,
                "status": sres.status,
                "actual": sres.actual,
                "expected": sres.expected,
                "error_category": sres.error_category,
                "duration_ms": sres.duration_ms,
                "screenshot_key": shot_key,
            }
        )

    if result.outcome in {"fail", "blocked"}:
        _create_finding(
            session,
            project_id,
            run_id=run.id,
            build_id=approval.build_id,
            rule_id="workflow.assertion" if result.outcome == "fail" else "workflow.runner_blocked",
            category="assertion_failure" if result.outcome == "fail" else "runner_or_scope",
            title=f"{wf.display_id}: {result.summary[:180]}",
            actual=result.summary,
            expected="Workflow steps and assertions succeed" if result.outcome == "fail" else None,
            expected_source="approved_workflow" if result.outcome == "fail" else None,
            suspected_severity="High" if result.outcome == "fail" else "Medium",
            confidence_label="asserted" if result.outcome == "fail" else "blocked",
            evidence_key=failure_shot_key,
        )

    run.state = "completed" if result.outcome != "canceled" else "canceled"
    run.outcome = result.outcome
    run.summary = result.summary
    run.completed_at = utc_now()
    session.commit()
    return {
        "run_id": run.id,
        "workflow_id": wf.id,
        "workflow_revision_no": rev.revision_no,
        "state": run.state,
        "outcome": run.outcome,
        "summary": run.summary,
        "final_url": result.final_url,
        "steps": saved_steps,
        "events": [
            {"kind": e.kind, "message": e.message, "route": e.route, "status_code": e.status_code}
            for e in result.events
        ],
    }


def export_workflow_script(session: Session, project_id: str, workflow_id: str) -> str:
    wf = get_scoped_or_404(session, Workflow, project_id, workflow_id, "Workflow")
    rev = session.get(WorkflowRevision, wf.current_revision_id) if wf.current_revision_id else None
    if rev is None:
        raise ValidationError("Workflow has no revision to export.")
    plan = ActionPlan.model_validate(
        {
            "schema_version": 1,
            "adapter": "web",
            "name": wf.title,
            "steps": rev.steps_json,
            "allow_mutations": rev.allow_mutations,
        }
    )
    return export_playwright_python(plan)


def review_finding(
    session: Session,
    project_id: str,
    finding_id: str,
    *,
    expected_version: int,
    status: str,
    review_note: str = "",
) -> Finding:
    fnd = get_scoped_or_404(session, Finding, project_id, finding_id, "Finding")
    if fnd.version != expected_version:
        raise ConflictError("Finding version conflict. Reload and retry.")
    norm = status.upper().strip()
    if norm not in VALID_FINDING_STATUSES:
        raise ValidationError(f"Invalid finding status '{status}'.")
    fnd.status = norm
    fnd.review_note = review_note.strip()
    fnd.version += 1
    fnd.updated_at = utc_now()
    session.commit()
    session.refresh(fnd)
    return fnd
