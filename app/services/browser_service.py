"""Phase 2 domain services: browser sessions, captures, workflows, approvals, runs, and findings."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import (
    BrowserSession,
    Build,
    Environment,
    Finding,
    Observation,
    Requirement,
    TestCase,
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
from app.policy.memory import enforce_memory_safeguard
from app.runners.auth_state_store import auth_state_store
from app.runners.browser import capture_page_snapshot, run_workflow_plan
from app.runners.contracts import ActionPlan, export_playwright_python
from app.runners.policy_adapter import (
    compute_plan_hash,
    extract_origin,
    is_url_in_scope,
    validate_browser_environment,
    verify_workflow_approval,
)
from app.runners.session_manager import session_manager

VALID_FINDING_STATUSES = frozenset(
    {
        "NEW",
        "NEEDS_REVIEW",
        "CONFIRMED",
        "FALSE_POSITIVE",
        "REJECTED",
        "NEEDS_CLARIFICATION",
        "DUPLICATE",
    }
)


def _emergency_browser_cleanup() -> None:
    session_manager.stop_all()
    auth_state_store.clear_all()


def save_session_auth_state(
    session: Session,
    settings: Settings,
    project_id: str,
    session_id: str,
) -> dict[str, Any]:
    """Capture Playwright storage_state from an active live session into RAM only."""
    bs, live = _require_live_session(session, project_id, session_id)
    env = get_scoped_or_404(session, Environment, project_id, bs.environment_id, "Environment")
    if env.kind.strip().lower() in {"production", "unknown"}:
        raise PolicyDeniedError(
            "Saving auth state is strictly prohibited for production/unknown environments.",
            code="auth_state_env_denied",
        )
    try:
        storage_state = live.call("export_storage_state")
    except ValueError as exc:
        raise PolicyDeniedError(str(exc), code="out_of_scope_url") from exc
    meta = auth_state_store.save(
        project_id,
        env.id,
        storage_state,
        env_kind=env.kind,
        ttl_seconds=settings.auth_state_ttl_seconds,
    )
    record_audit_event(
        session,
        project_id=project_id,
        event_type="auth_state_saved_memory",
        object_type="environment",
        object_id=env.id,
        details={
            "cookie_count": meta["cookie_count"],
            "origin_count": meta["origin_count"],
            "expires_at": meta["expires_at"],
            "persisted_to_disk": False,
        },
    )
    session.commit()
    return meta


def get_env_auth_state_metadata(
    session: Session,
    project_id: str,
    environment_id: str,
) -> dict[str, Any]:
    """Return non-secret metadata only for saved in-memory auth state."""
    env = get_scoped_or_404(session, Environment, project_id, environment_id, "Environment")
    return auth_state_store.get_metadata(project_id, env.id)


def clear_env_auth_state(
    session: Session,
    project_id: str,
    environment_id: str,
) -> dict[str, Any]:
    """Immediately erase saved in-memory auth state for (project_id, environment_id)."""
    env = get_scoped_or_404(session, Environment, project_id, environment_id, "Environment")
    cleared = auth_state_store.clear(project_id, env.id)
    record_audit_event(
        session,
        project_id=project_id,
        event_type="auth_state_cleared",
        object_type="environment",
        object_id=env.id,
        details={"cleared": cleared},
    )
    session.commit()
    return {"cleared": cleared, **auth_state_store.get_metadata(project_id, env.id)}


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
    launch_live: bool = False,
    headless: bool = True,
    start_url: str | None = None,
    idle_timeout_seconds: int = 900,
    reuse_auth_state: bool = False,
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
    if launch_live:
        allowed_origins = list(
            {origin, *[extract_origin(o) for o in (env.allowed_origins_json or [])]}
        )
        init_url = (start_url or env.base_url).strip()
        if not is_url_in_scope(
            init_url, allowed_origins=allowed_origins, allowed_paths=bs.scope_paths_json or None
        ):
            session.rollback()
            raise PolicyDeniedError(
                "Requested start URL is outside the approved environment scope.",
                code="out_of_scope_url",
            )
        saved_state = (
            auth_state_store.get(project_id, env.id, env_kind=env.kind)
            if reuse_auth_state
            else None
        )
        try:
            live = session_manager.start(
                session_id=bs.id,
                project_id=project_id,
                start_url=init_url,
                allowed_origins=allowed_origins,
                allowed_paths=bs.scope_paths_json or None,
                viewport_width=bs.viewport_width,
                viewport_height=bs.viewport_height,
                headless=headless,
                idle_timeout_seconds=idle_timeout_seconds,
                storage_state=saved_state,
            )
            bs.current_url = live.current_url
            bs.page_title = live.page_title
        except Exception as exc:
            session.rollback()
            raise ConflictError(str(exc)) from exc
    record_audit_event(
        session,
        project_id=project_id,
        event_type="browser_session_started",
        object_type="browser_session",
        object_id=bs.id,
        details={"origin": origin, "mode": mode, "env_kind": env.kind, "launch_live": launch_live},
    )
    session.commit()
    session.refresh(bs)
    return bs


def recover_interrupted_sessions(session: Session) -> int:
    """Mark any stale 'active' browser sessions as interrupted on API startup."""
    rows = list(
        session.execute(select(BrowserSession).where(BrowserSession.state == "active"))
        .scalars()
        .all()
    )
    if not rows:
        return 0
    now = utc_now()
    for bs in rows:
        bs.state = "interrupted"
        bs.ended_at = now
        bs.heartbeat_at = now
    session.commit()
    return len(rows)


def stop_browser_session(session: Session, project_id: str, session_id: str) -> BrowserSession:
    bs = get_scoped_or_404(session, BrowserSession, project_id, session_id, "Browser session")
    session_manager.stop(session_id=bs.id, project_id=project_id)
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


def _require_live_session(
    session: Session, project_id: str, session_id: str
) -> tuple[BrowserSession, Any]:
    bs = get_scoped_or_404(session, BrowserSession, project_id, session_id, "Browser session")
    if bs.state != "active":
        raise ConflictError("Browser session is not active.")
    live = session_manager.get(bs.id, project_id)
    if live is None:
        raise ConflictError(
            "No live persistent browser context is attached to this session. Launch a live session first."
        )
    return bs, live


def get_live_session_status(session: Session, project_id: str, session_id: str) -> dict[str, Any]:
    bs = get_scoped_or_404(session, BrowserSession, project_id, session_id, "Browser session")
    live = session_manager.get(bs.id, project_id)
    if live is None:
        return {
            "session_id": bs.id,
            "state": bs.state,
            "live": False,
            "route": bs.current_url,
            "title": bs.page_title,
        }
    info = live.call("status")
    return {**info, "state": bs.state, "live": True}


def navigate_live_session(
    session: Session, project_id: str, session_id: str, *, url: str
) -> dict[str, Any]:
    bs, live = _require_live_session(session, project_id, session_id)
    try:
        out = live.call("navigate", {"url": url.strip()})
    except ValueError as exc:
        raise PolicyDeniedError(str(exc), code="out_of_scope_url") from exc
    bs.current_url = str(out.get("route") or "")
    bs.page_title = str(out.get("title") or "")
    bs.heartbeat_at = utc_now()
    session.commit()
    return dict(out)


def capture_live_session_page(
    session: Session, settings: Settings, project_id: str, session_id: str
) -> dict[str, Any]:
    bs, live = _require_live_session(session, project_id, session_id)
    try:
        inventory, screenshot_bytes, events = live.call(
            "capture_current",
            {
                "mask_sensitive": settings.screenshot_mask_sensitive,
                "mask_selectors": settings.effective_screenshot_mask_selectors(),
                "mask_color": settings.screenshot_mask_color,
            },
        )
    except ValueError as exc:
        raise PolicyDeniedError(str(exc), code="out_of_scope_url") from exc

    shot_key, shot_sha = write_bytes_atomic(
        settings.attachments_dir, project_id, "png", screenshot_bytes
    )
    events_list = [
        {"kind": e.kind, "message": e.message, "route": e.route, "status_code": e.status_code}
        for e in events
    ]
    obs = Observation(
        project_id=project_id,
        session_id=bs.id,
        build_id=bs.build_id,
        source="browser_live",
        route=str(inventory.get("sanitized_url") or bs.current_url),
        check_key="live_page_capture",
        observed_value_json={"inventory": inventory, "events": events_list},
        viewport=f"{bs.viewport_width}x{bs.viewport_height}",
        screenshot_key=shot_key,
        screenshot_sha256=shot_sha,
    )
    session.add(obs)
    session.flush()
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
    }


def scan_live_session_page(
    session: Session, settings: Settings, project_id: str, session_id: str
) -> dict[str, Any]:
    from app.inspections.text_rules import run_text_rules
    from app.inspections.ui_rules import run_layout_rules

    warn_pct, susp_pct, shut_pct = settings.effective_memory_thresholds()
    mem_snap = enforce_memory_safeguard(
        enabled=settings.memory_safeguards_enabled,
        warn_pct=warn_pct,
        suspend_pct=susp_pct,
        shutdown_pct=shut_pct,
        enforce_emergency_cleanup=(
            settings.environment_mode == "production" or settings.emergency_cleanup_enabled
        ),
        on_shutdown=_emergency_browser_cleanup,
    )
    bs, live = _require_live_session(session, project_id, session_id)
    try:
        raw = live.call(
            "scan_current",
            {
                "mask_sensitive": settings.screenshot_mask_sensitive,
                "mask_selectors": settings.effective_screenshot_mask_selectors(),
                "mask_color": settings.screenshot_mask_color,
            },
        )
    except ValueError as exc:
        raise PolicyDeniedError(str(exc), code="out_of_scope_url") from exc

    shot_key, shot_sha = write_bytes_atomic(
        settings.attachments_dir, project_id, "png", raw["screenshot_bytes"]
    )
    route = str(raw.get("route") or bs.current_url)
    text_cands = run_text_rules(raw.get("text_items") or [], route=route)
    layout_cands = run_layout_rules(raw.get("layout") or {}, route=route)
    obs = Observation(
        project_id=project_id,
        session_id=bs.id,
        build_id=bs.build_id,
        source="ui_scan_live",
        route=route,
        check_key="live_ui_text_layout_scan",
        observed_value_json={
            "title": raw.get("title", ""),
            "text_findings_count": len(text_cands),
            "layout_findings_count": len(layout_cands),
        },
        viewport=str(raw.get("viewport") or ""),
        screenshot_key=shot_key,
        screenshot_sha256=shot_sha,
    )
    session.add(obs)
    session.flush()
    created: list[dict[str, Any]] = []
    for tc in text_cands:
        fnd = _create_finding(
            session,
            project_id,
            observation_id=obs.id,
            build_id=bs.build_id,
            rule_id=tc.rule_id,
            category=tc.category,
            title=tc.title,
            actual=f"{tc.detail} Excerpt: '{tc.excerpt}' (location: {tc.location})",
            expected=tc.expected_hint,
            expected_source="deterministic_rule" if tc.expected_hint else None,
            suspected_severity=tc.suspected_severity,
            confidence_label=tc.confidence,
            evidence_key=shot_key,
            rationale=tc.rationale,
            element_selector=tc.element_selector,
            repro_steps=tc.repro_steps,
        )
        created.append(
            {"id": fnd.id, "display_id": fnd.display_id, "title": fnd.title, "rule_id": fnd.rule_id}
        )
    for lc in layout_cands:
        fnd = _create_finding(
            session,
            project_id,
            observation_id=obs.id,
            build_id=bs.build_id,
            rule_id=lc.rule_id,
            category=lc.category,
            title=lc.title,
            actual=lc.actual,
            expected=lc.expected_hint,
            expected_source="deterministic_rule" if lc.expected_hint else None,
            suspected_severity=lc.suspected_severity,
            confidence_label=lc.confidence,
            evidence_key=shot_key,
            rationale=lc.rationale,
            element_selector=lc.element_selector,
            repro_steps=lc.repro_steps,
        )
        created.append(
            {"id": fnd.id, "display_id": fnd.display_id, "title": fnd.title, "rule_id": fnd.rule_id}
        )
    bs.heartbeat_at = utc_now()
    session.commit()
    return {
        "observation_id": obs.id,
        "route": route,
        "viewport": obs.viewport,
        "screenshot_key": shot_key,
        "text_findings_count": len(text_cands),
        "layout_findings_count": len(layout_cands),
        "findings_created": created,
        "memory": mem_snap.to_dict(),
    }


def field_check_live_session_page(
    session: Session,
    project_id: str,
    session_id: str,
    *,
    field_selector: str,
    field_name: str,
    input_type: str = "text",
    required: bool | None = None,
    min_length: int | None = None,
    max_length: int | None = None,
    min_num: int | None = None,
    max_num: int | None = None,
) -> dict[str, Any]:
    from app.inspections.input_cases import generate_field_matrix

    bs, live = _require_live_session(session, project_id, session_id)
    cases = generate_field_matrix(
        field_name=field_name.strip() or "field",
        input_type=input_type,
        required=required,
        min_length=min_length,
        max_length=max_length,
        min_num=min_num,
        max_num=max_num,
    )
    try:
        res = live.call("field_check", {"field_selector": field_selector.strip(), "cases": cases})
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    outcomes = res["outcomes"]
    counts = {"pass": 0, "fail": 0, "candidate": 0}
    for o in outcomes:
        counts[o["status"]] = counts.get(o["status"], 0) + 1
    bs.heartbeat_at = utc_now()
    session.commit()
    return {"route": res["route"], "field_name": field_name, "counts": counts, "outcomes": outcomes}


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
    rationale: str = "",
    element_selector: str = "",
    repro_steps: list[str] | None = None,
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
        rationale=rationale,
        element_selector=element_selector[:255],
        repro_steps_json=list(repro_steps or []),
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
    reuse_auth_state: bool = False,
) -> dict[str, Any]:
    bs = get_scoped_or_404(session, BrowserSession, project_id, session_id, "Browser session")
    if bs.state != "active":
        raise ConflictError("Browser session is not active.")
    env = get_scoped_or_404(session, Environment, project_id, bs.environment_id, "Environment")
    allowed_origins = list(
        {bs.scope_origin, *[extract_origin(o) for o in (env.allowed_origins_json or [])]}
    )
    if not is_url_in_scope(
        url, allowed_origins=allowed_origins, allowed_paths=bs.scope_paths_json or None
    ):
        raise PolicyDeniedError(
            "Requested capture URL is outside the approved environment scope.",
            code="out_of_scope_url",
        )
    saved_state = (
        auth_state_store.get(project_id, env.id, env_kind=env.kind) if reuse_auth_state else None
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
            mask_sensitive=settings.screenshot_mask_sensitive,
            mask_selectors=settings.effective_screenshot_mask_selectors(),
            mask_color=settings.screenshot_mask_color,
            storage_state=saved_state,
        )
    except ValueError as exc:
        raise PolicyDeniedError(str(exc), code="out_of_scope_redirect") from exc

    shot_key, shot_sha = write_bytes_atomic(
        settings.attachments_dir, project_id, "png", screenshot_bytes
    )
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
        bad_srcs = [
            img.get("src", "") for img in (inventory.get("images") or []) if img.get("broken")
        ]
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


def _emergency_cleanup() -> None:
    session_manager.stop_all()
    auth_state_store.clear_all()


def discover_project_forms(
    session: Session,
    settings: Settings,
    project_id: str,
    *,
    environment_id: str,
    url: str,
    reuse_auth_state: bool = False,
) -> dict[str, Any]:
    """Read-only structured form discovery & reviewable draft workflow suggestions."""
    from app.runners.form_discovery import discover_forms_on_page

    get_project_or_404(session, project_id)
    env = get_scoped_or_404(session, Environment, project_id, environment_id, "Environment")
    origin = validate_browser_environment(env.kind, env.base_url, env.allowed_paths_json or None)
    allowed_origins = list({origin, *[extract_origin(o) for o in (env.allowed_origins_json or [])]})
    allowed_paths = list(env.allowed_paths_json) if env.allowed_paths_json else None
    if not is_url_in_scope(url, allowed_origins=allowed_origins, allowed_paths=allowed_paths):
        raise PolicyDeniedError(
            "Discovery URL is outside the approved environment scope.",
            code="out_of_scope_url",
        )
    warn_pct, susp_pct, shut_pct = settings.effective_memory_thresholds()
    enforce_memory_safeguard(
        enabled=settings.memory_safeguards_enabled,
        warn_pct=warn_pct,
        suspend_pct=susp_pct,
        shutdown_pct=shut_pct,
        enforce_emergency_cleanup=(
            settings.environment_mode == "production" or settings.emergency_cleanup_enabled
        ),
        on_shutdown=_emergency_cleanup,
    )
    saved_state = (
        auth_state_store.get(project_id, env.id, env_kind=env.kind) if reuse_auth_state else None
    )
    try:
        return discover_forms_on_page(
            url=url,
            allowed_origins=allowed_origins,
            allowed_paths=allowed_paths,
            storage_state=saved_state,
            timeout_ms=settings.run_step_timeout_seconds * 1000,
            headless=True,
        )
    except ValueError as exc:
        raise PolicyDeniedError(str(exc), code="out_of_scope_url") from exc


def create_workflow(
    session: Session,
    project_id: str,
    *,
    title: str,
    plan_dict: dict[str, Any],
    case_id: str | None = None,
    requirement_id: str | None = None,
    unresolved_questions: list[str] | None = None,
) -> tuple[Workflow, WorkflowRevision]:
    get_project_or_404(session, project_id)
    if case_id:
        get_scoped_or_404(session, TestCase, project_id, case_id, "Test case")
    if requirement_id:
        get_scoped_or_404(session, Requirement, project_id, requirement_id, "Requirement")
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
        requirement_id=requirement_id,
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
    case_id: str | None = None,
    requirement_id: str | None = None,
    unresolved_questions: list[str] | None = None,
) -> tuple[Workflow, WorkflowRevision]:
    wf = get_scoped_or_404(session, Workflow, project_id, workflow_id, "Workflow")
    if wf.version != expected_version:
        raise ConflictError(
            f"Workflow version conflict (expected {expected_version}, current {wf.version})."
        )
    if case_id is not None:
        if case_id:
            get_scoped_or_404(session, TestCase, project_id, case_id, "Test case")
        wf.case_id = case_id or None
    if requirement_id is not None:
        if requirement_id:
            get_scoped_or_404(session, Requirement, project_id, requirement_id, "Requirement")
        wf.requirement_id = requirement_id or None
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
            "Workflow contains mutating actions (fill/select/check/clear/press). "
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
    reuse_auth_state: bool = False,
) -> dict[str, Any]:
    wf = get_scoped_or_404(session, Workflow, project_id, workflow_id, "Workflow")
    approval = get_scoped_or_404(
        session, WorkflowApproval, project_id, approval_id, "Workflow approval"
    )
    rev = session.get(WorkflowRevision, approval.workflow_revision_id)
    if rev is None or rev.workflow_id != wf.id:
        raise PolicyDeniedError("Approval does not match this workflow.")
    env = get_scoped_or_404(
        session, Environment, project_id, approval.environment_id, "Environment"
    )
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

    # Atomically consume single-use approval BEFORE launching external actions (race-safe!).
    consumed_res: CursorResult[Any] = session.execute(  # type: ignore[assignment]
        update(WorkflowApproval)
        .where(
            WorkflowApproval.id == approval.id,
            WorkflowApproval.project_id == project_id,
            WorkflowApproval.consumed_at.is_(None),
        )
        .values(consumed_at=utc_now())
    )
    if consumed_res.rowcount != 1:
        session.rollback()
        raise PolicyDeniedError(
            "Single-use approval has already been consumed.", code="approval_consumed"
        )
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
    saved_state = (
        auth_state_store.get(project_id, env.id, env_kind=env.kind) if reuse_auth_state else None
    )
    result = run_workflow_plan(
        plan,
        base_origin=origin,
        allowed_origins=allowed_origins,
        allowed_paths=env.allowed_paths_json or None,
        step_timeout_ms=settings.run_step_timeout_seconds * 1000,
        run_timeout_s=float(settings.run_timeout_seconds),
        headless=headless,
        secrets=secrets,
        mask_sensitive=settings.screenshot_mask_sensitive,
        mask_selectors=settings.effective_screenshot_mask_selectors(),
        mask_color=settings.screenshot_mask_color,
        storage_state=saved_state,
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
                "current_url": sres.current_url,
                "timestamp_utc": sres.timestamp_utc,
                "network_meta": sres.network_meta,
            }
        )

    if result.outcome in {"fail", "blocked"}:
        failed_step = result.step_results[-1] if result.step_results else None
        is_assertion = result.outcome == "fail"
        err_cat = (failed_step.error_category if failed_step else "") or (
            "assertion" if is_assertion else "runner"
        )
        req_id = getattr(wf, "requirement_id", None)
        case_id = getattr(wf, "case_id", None)
        net_line = ""
        if failed_step and failed_step.network_meta:
            import json as _json

            net_line = f" | Network: {_json.dumps(failed_step.network_meta, sort_keys=True)}"
        trace_parts = [f"Workflow: {wf.display_id}"]
        if req_id:
            trace_parts.append(f"RequirementID: {req_id}")
        if case_id:
            trace_parts.append(f"TestCaseID: {case_id}")
        if failed_step:
            trace_parts.append(f"FailedStep: #{failed_step.step_index} ({failed_step.action})")
            if failed_step.current_url:
                trace_parts.append(f"URL: {failed_step.current_url}")
            if failed_step.timestamp_utc:
                trace_parts.append(f"TimestampUTC: {failed_step.timestamp_utc}")
        actual_detail = (
            f"{failed_step.actual}{net_line} [{'; '.join(trace_parts)}]"
            if failed_step
            else result.summary
        )
        expected_detail = (
            (failed_step.expected or "Workflow assertion succeeds")
            if is_assertion and failed_step
            else None
        )
        repro_steps = [
            f"Step {sr.step_index}: {sr.action}"
            + (f" — {sr.expected}" if sr.expected else "")
            + (f" [status={sr.status}]" if sr.status != "pass" else "")
            for sr in result.step_results
        ]
        _create_finding(
            session,
            project_id,
            run_id=run.id,
            build_id=approval.build_id,
            rule_id="workflow.assertion" if is_assertion else f"workflow.blocked_{err_cat}",
            category="assertion_failure" if is_assertion else "runner_or_scope",
            title=f"{wf.display_id}: {result.summary[:180]}",
            actual=actual_detail,
            expected=expected_detail,
            expected_source="approved_workflow" if is_assertion else None,
            suspected_severity="High" if is_assertion else "Medium",
            confidence_label="asserted" if is_assertion else "blocked",
            evidence_key=failure_shot_key,
            rationale=(
                f"Deterministic functional assertion failed at step {failed_step.step_index} "
                f"({failed_step.action}) while running approved workflow {wf.display_id}."
                if is_assertion and failed_step
                else f"Workflow execution stopped with category '{err_cat}' (not classified as an application defect)."
            ),
            repro_steps=repro_steps,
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
