"""Phase 3 domain services: UI/text/layout scans, visual baselines, exceptions, and field matrices.

All checks are deterministic and run fully offline with AI_PROVIDER=disabled (SRS v2.0 P3-01..P3-10).
Never auto-confirms defects; all findings enter the review queue with status="NEW".
"""

from __future__ import annotations

import hashlib
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import (
    Environment,
    Finding,
    FindingRuleException,
    Observation,
    VisualBaseline,
)
from app.db.repositories import (
    get_project_or_404,
    get_scoped_or_404,
    next_display_id,
    record_audit_event,
)
from app.domain.enums import NotFoundError, PolicyDeniedError, ValidationError
from app.evidence.storage import read_bytes_safe, write_bytes_atomic
from app.inspections.accessibility import AUTOMATED_A11Y_DISCLAIMER, run_a11y_rules
from app.inspections.input_cases import generate_field_matrix, serialize_field_matrix
from app.inspections.taxonomy import (
    classify_rule_to_category,
    normalize_confidence,
    normalize_severity,
)
from app.inspections.text_rules import run_text_rules
from app.inspections.ui_rules import run_layout_rules
from app.inspections.visual_diff import compare_screenshots
from app.policy.memory import enforce_memory_safeguard
from app.runners.auth_state_store import auth_state_store
from app.runners.policy_adapter import (
    extract_origin,
    is_url_in_scope,
    validate_browser_environment,
)
from app.runners.session_manager import session_manager
from app.runners.ui_runner import run_field_validation_matrix, run_ui_scan


def create_rule_exception(
    session: Session,
    project_id: str,
    *,
    rule_id: str,
    pattern: str,
    reason: str = "",
) -> FindingRuleException:
    get_project_or_404(session, project_id)
    pat = pattern.strip()
    rid = rule_id.strip() or "*"
    if not pat:
        raise ValidationError("Exception pattern cannot be empty.")
    exc = FindingRuleException(
        project_id=project_id,
        rule_id=rid[:64],
        pattern=pat[:255],
        reason=reason.strip(),
    )
    session.add(exc)
    session.flush()
    record_audit_event(
        session,
        project_id=project_id,
        event_type="finding_rule_exception_created",
        object_type="finding_rule_exception",
        object_id=exc.id,
        details={"rule_id": exc.rule_id, "pattern": exc.pattern},
    )
    session.commit()
    session.refresh(exc)
    return exc


def list_rule_exceptions(session: Session, project_id: str) -> list[FindingRuleException]:
    get_project_or_404(session, project_id)
    return list(
        session.execute(
            select(FindingRuleException)
            .where(FindingRuleException.project_id == project_id)
            .order_by(FindingRuleException.created_at.desc())
        )
        .scalars()
        .all()
    )


def delete_rule_exception(session: Session, project_id: str, exception_id: str) -> None:
    exc = get_scoped_or_404(
        session, FindingRuleException, project_id, exception_id, "Rule exception"
    )
    session.delete(exc)
    session.commit()


def _upsert_finding(
    session: Session,
    project_id: str,
    *,
    fingerprint: str,
    observation_id: str | None,
    rule_id: str,
    category: str,
    title: str,
    actual: str,
    expected: str | None = None,
    expected_source: str | None = None,
    suspected_severity: str = "Low",
    confidence_label: str = "candidate",
    evidence_key: str | None = None,
    rationale: str = "",
    element_selector: str = "",
    repro_steps: list[str] | None = None,
) -> tuple[Finding, bool]:
    """Create a candidate finding or deduplicate by stable fingerprint within project (P3-10)."""
    existing = session.execute(
        select(Finding)
        .where(
            Finding.project_id == project_id,
            Finding.fingerprint == fingerprint,
            Finding.status != "REJECTED",
        )
        .order_by(Finding.created_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    if existing is not None:
        if observation_id is not None:
            existing.observation_id = observation_id
        if evidence_key is not None:
            existing.evidence_key = evidence_key
        session.flush()
        return existing, False

    display_id = next_display_id(session, project_id, "finding", "FND")
    fnd = Finding(
        project_id=project_id,
        display_id=display_id,
        observation_id=observation_id,
        rule_id=rule_id[:64],
        category=category[:48],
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
        fingerprint=fingerprint[:64],
    )
    session.add(fnd)
    session.flush()
    return fnd, True


def _is_suppressed_by_exceptions(
    exceptions: list[FindingRuleException],
    rule_id: str,
    text: str,
) -> bool:
    low_text = text.lower()
    for exc in exceptions:
        if exc.rule_id not in {"*", rule_id}:
            continue
        if exc.pattern.lower() in low_text:
            return True
    return False


def _validate_scope(
    session: Session, project_id: str, environment_id: str, url: str
) -> tuple[Environment, list[str], list[str] | None]:
    env = get_scoped_or_404(session, Environment, project_id, environment_id, "Environment")
    origin = validate_browser_environment(env.kind, env.base_url, env.allowed_paths_json or None)
    allowed_origins = list({origin, *[extract_origin(o) for o in (env.allowed_origins_json or [])]})
    allowed_paths = list(env.allowed_paths_json) if env.allowed_paths_json else None
    if not is_url_in_scope(url, allowed_origins=allowed_origins, allowed_paths=allowed_paths):
        raise PolicyDeniedError(
            "Requested URL is outside the approved environment scope.",
            code="out_of_scope_url",
        )
    return env, allowed_origins, allowed_paths


def _emergency_cleanup() -> None:
    session_manager.stop_all()
    auth_state_store.clear_all()


def run_project_ui_scan(
    session: Session,
    settings: Settings,
    project_id: str,
    *,
    environment_id: str,
    url: str,
    viewports: list[tuple[int, int]] | None = None,
    allowlisted_terms: list[str] | None = None,
    ignored_patterns: list[str] | None = None,
    preferred_terms: dict[str, str] | None = None,
    reuse_auth_state: bool = False,
) -> dict[str, Any]:
    """Run deterministic text + layout scan across approved viewports and persist findings."""
    get_project_or_404(session, project_id)
    env, allowed_origins, allowed_paths = _validate_scope(session, project_id, environment_id, url)
    warn_pct, susp_pct, shut_pct = settings.effective_memory_thresholds()
    mem_snap = enforce_memory_safeguard(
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
    targets = viewports or [(1440, 900)]
    for vw, vh in targets:
        if not (320 <= vw <= 2560 and 320 <= vh <= 2560):
            raise ValidationError(f"Viewport {vw}x{vh} out of supported range (320-2560).")

    db_exceptions = list_rule_exceptions(session, project_id)
    merged_allowlist = list(allowlisted_terms or []) + [
        exc.pattern for exc in db_exceptions if exc.rule_id in {"*", "text.*", "text.allowlist"}
    ]

    try:
        raw_results = run_ui_scan(
            url=url,
            allowed_origins=allowed_origins,
            allowed_paths=allowed_paths,
            viewports=targets,
            timeout_ms=settings.run_step_timeout_seconds * 1000,
            mask_sensitive=settings.screenshot_mask_sensitive,
            mask_selectors=settings.effective_screenshot_mask_selectors(),
            mask_color=settings.screenshot_mask_color,
            storage_state=saved_state,
        )
    except ValueError as exc:
        raise PolicyDeniedError(str(exc), code="out_of_scope_redirect") from exc

    scans_out: list[dict[str, Any]] = []
    total_created = 0
    total_dedup = 0

    for item in raw_results:
        route = str(item.get("route") or url)
        viewport = str(item.get("viewport") or "")
        shot_bytes = item.get("screenshot_bytes") or b""
        shot_key, shot_sha = write_bytes_atomic(
            settings.attachments_dir, project_id, "png", shot_bytes
        )
        text_items = item.get("text_items") or []
        layout_data = item.get("layout") or {}
        a11y_data = item.get("a11y") or {}

        text_cands = [
            tc
            for tc in run_text_rules(
                text_items,
                route=route,
                allowlisted_terms=merged_allowlist,
                ignored_patterns=ignored_patterns,
                preferred_terms=preferred_terms,
            )
            if not _is_suppressed_by_exceptions(db_exceptions, tc.rule_id, tc.excerpt)
        ]
        layout_cands = [
            lc
            for lc in run_layout_rules(layout_data, route=route)
            if not _is_suppressed_by_exceptions(
                db_exceptions, lc.rule_id, f"{lc.title} {lc.actual}"
            )
        ]
        a11y_cands = [
            ac
            for ac in run_a11y_rules(a11y_data, route=route)
            if not _is_suppressed_by_exceptions(
                db_exceptions, ac.rule_id, f"{ac.title} {ac.actual}"
            )
        ]

        obs = Observation(
            project_id=project_id,
            source="ui_scan",
            route=route,
            check_key="ui_text_layout_scan",
            observed_value_json={
                "title": item.get("title", ""),
                "text_count": len(text_items),
                "layout": layout_data,
                "text_findings_count": len(text_cands),
                "layout_findings_count": len(layout_cands),
                "a11y_findings_count": len(a11y_cands),
                "a11y_disclaimer": AUTOMATED_A11Y_DISCLAIMER,
            },
            viewport=viewport,
            screenshot_key=shot_key,
            screenshot_sha256=shot_sha,
        )
        session.add(obs)
        session.flush()

        created_ids: list[str] = []
        dedup_ids: list[str] = []

        for tc in text_cands:
            fnd, is_new = _upsert_finding(
                session,
                project_id,
                fingerprint=tc.fingerprint,
                observation_id=obs.id,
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
            if is_new:
                created_ids.append(fnd.display_id)
                total_created += 1
            else:
                dedup_ids.append(fnd.display_id)
                total_dedup += 1

        for lc in layout_cands:
            fnd, is_new = _upsert_finding(
                session,
                project_id,
                fingerprint=lc.fingerprint,
                observation_id=obs.id,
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
            if is_new:
                created_ids.append(fnd.display_id)
                total_created += 1
            else:
                dedup_ids.append(fnd.display_id)
                total_dedup += 1

        for ac in a11y_cands:
            fnd, is_new = _upsert_finding(
                session,
                project_id,
                fingerprint=ac.fingerprint,
                observation_id=obs.id,
                rule_id=ac.rule_id,
                category=classify_rule_to_category(ac.rule_id).value,
                title=ac.title,
                actual=ac.actual,
                expected=ac.expected_hint,
                expected_source="structural_a11y_check",
                suspected_severity=normalize_severity(ac.severity).value,
                confidence_label=normalize_confidence(ac.confidence).value,
                evidence_key=shot_key,
                rationale=ac.rationale,
                element_selector=ac.selector,
                repro_steps=ac.repro_steps,
            )
            if is_new:
                created_ids.append(fnd.display_id)
                total_created += 1
            else:
                dedup_ids.append(fnd.display_id)
                total_dedup += 1

        scans_out.append(
            {
                "observation_id": obs.id,
                "route": route,
                "viewport": viewport,
                "title": item.get("title", ""),
                "screenshot_key": shot_key,
                "screenshot_sha256": shot_sha,
                "a11y_disclaimer": AUTOMATED_A11Y_DISCLAIMER,
                "text_findings": [
                    {
                        "rule_id": c.rule_id,
                        "defect_category": classify_rule_to_category(c.rule_id).value,
                        "title": c.title,
                        "excerpt": c.excerpt,
                        "location": c.location,
                        "element_selector": c.element_selector,
                        "rationale": c.rationale,
                        "expected": c.expected_hint,
                        "confidence": normalize_confidence(c.confidence).value,
                        "fingerprint": c.fingerprint,
                        "suspected_severity": normalize_severity(c.suspected_severity).value,
                    }
                    for c in text_cands
                ],
                "layout_findings": [
                    {
                        "rule_id": c.rule_id,
                        "defect_category": classify_rule_to_category(c.rule_id).value,
                        "title": c.title,
                        "actual": c.actual,
                        "viewport": c.viewport,
                        "element_selector": c.element_selector,
                        "rationale": c.rationale,
                        "expected": c.expected_hint,
                        "confidence": normalize_confidence(c.confidence).value,
                        "fingerprint": c.fingerprint,
                        "suspected_severity": normalize_severity(c.suspected_severity).value,
                    }
                    for c in layout_cands
                ],
                "a11y_findings": [
                    {
                        "rule_id": c.rule_id,
                        "defect_category": classify_rule_to_category(c.rule_id).value,
                        "title": c.title,
                        "actual": c.actual,
                        "element_selector": c.selector,
                        "rationale": c.rationale,
                        "expected": c.expected_hint,
                        "confidence": normalize_confidence(c.confidence).value,
                        "fingerprint": c.fingerprint,
                        "suspected_severity": normalize_severity(c.severity).value,
                    }
                    for c in a11y_cands
                ],
                "findings_created": created_ids,
                "findings_deduplicated": dedup_ids,
            }
        )

    session.commit()
    return {
        "scans": scans_out,
        "total_findings_created": total_created,
        "total_findings_deduplicated": total_dedup,
        "memory": mem_snap.to_dict(),
    }


def approve_visual_baseline(
    session: Session,
    settings: Settings,
    project_id: str,
    *,
    observation_id: str,
    build_label: str = "",
    masks: list[list[int]] | None = None,
    tolerance_percent: float = 0.5,
) -> VisualBaseline:
    obs = get_scoped_or_404(session, Observation, project_id, observation_id, "Observation")
    if not obs.screenshot_key:
        raise ValidationError("Selected observation has no screenshot to approve as baseline.")
    try:
        read_bytes_safe(settings.attachments_dir, obs.screenshot_key)
    except FileNotFoundError as exc:
        raise NotFoundError("Baseline screenshot file is missing on disk.") from exc

    clean_masks: list[list[int]] = []
    for box in masks or []:
        if len(box) != 4:
            raise ValidationError("Each mask must be [x1, y1, x2, y2].")
        clean_masks.append([int(v) for v in box])

    if not (0.0 <= tolerance_percent <= 100.0):
        raise ValidationError("tolerance_percent must be between 0.0 and 100.0.")

    bl = VisualBaseline(
        project_id=project_id,
        route=obs.route,
        viewport=obs.viewport,
        build_label=build_label.strip()[:120],
        screenshot_key=obs.screenshot_key,
        screenshot_sha256=obs.screenshot_sha256,
        masks_json=clean_masks,
        tolerance_percent=str(round(tolerance_percent, 3)),
    )
    session.add(bl)
    session.flush()
    record_audit_event(
        session,
        project_id=project_id,
        event_type="visual_baseline_approved",
        object_type="visual_baseline",
        object_id=bl.id,
        details={"route": bl.route, "viewport": bl.viewport, "build_label": bl.build_label},
    )
    session.commit()
    session.refresh(bl)
    return bl


def list_visual_baselines(session: Session, project_id: str) -> list[VisualBaseline]:
    get_project_or_404(session, project_id)
    return list(
        session.execute(
            select(VisualBaseline)
            .where(VisualBaseline.project_id == project_id)
            .order_by(VisualBaseline.approved_at.desc())
        )
        .scalars()
        .all()
    )


def compare_visual_baseline(
    session: Session,
    settings: Settings,
    project_id: str,
    *,
    baseline_id: str,
    current_observation_id: str,
    tolerance_percent: float | None = None,
    masks: list[list[int]] | None = None,
) -> dict[str, Any]:
    bl = get_scoped_or_404(session, VisualBaseline, project_id, baseline_id, "Visual baseline")
    curr_obs = get_scoped_or_404(
        session, Observation, project_id, current_observation_id, "Observation"
    )
    if not curr_obs.screenshot_key:
        raise ValidationError("Current observation has no screenshot to compare.")

    try:
        base_bytes = read_bytes_safe(settings.attachments_dir, bl.screenshot_key)
        curr_bytes = read_bytes_safe(settings.attachments_dir, curr_obs.screenshot_key)
    except FileNotFoundError as exc:
        raise NotFoundError("One or both screenshots are missing on disk.") from exc

    tol = float(tolerance_percent) if tolerance_percent is not None else float(bl.tolerance_percent)
    raw_masks = masks if masks is not None else (bl.masks_json or [])
    mask_tuples: list[tuple[int, int, int, int]] = []
    for box in raw_masks:
        if len(box) != 4:
            raise ValidationError("Each mask must be [x1, y1, x2, y2].")
        mask_tuples.append((int(box[0]), int(box[1]), int(box[2]), int(box[3])))

    diff_res = compare_screenshots(
        base_bytes,
        curr_bytes,
        tolerance_percent=tol,
        masks=mask_tuples or None,
    )

    diff_key: str | None = None
    diff_sha = ""
    if diff_res.diff_image_bytes is not None:
        diff_key, diff_sha = write_bytes_atomic(
            settings.attachments_dir, project_id, "png", diff_res.diff_image_bytes
        )

    diff_obs = Observation(
        project_id=project_id,
        source="visual_diff",
        route=curr_obs.route,
        check_key="visual_baseline_compare",
        observed_value_json={
            "baseline_id": bl.id,
            "current_observation_id": curr_obs.id,
            "comparable": diff_res.comparable,
            "status": diff_res.status,
            "diff_percent": diff_res.diff_percent,
            "changed_pixels": diff_res.changed_pixels,
            "total_pixels": diff_res.total_pixels,
            "dimensions": diff_res.dimensions,
            "reason": diff_res.reason,
        },
        viewport=curr_obs.viewport,
        screenshot_key=diff_key,
        screenshot_sha256=diff_sha,
    )
    session.add(diff_obs)
    session.flush()

    finding_id: str | None = None
    if diff_res.status == "diff_detected":
        fp = hashlib.sha256(
            f"visual.diff|{bl.id}|{curr_obs.route}|{curr_obs.viewport}|{diff_res.diff_percent}".encode()
        ).hexdigest()[:20]
        fnd, _ = _upsert_finding(
            session,
            project_id,
            fingerprint=fp,
            observation_id=diff_obs.id,
            rule_id="visual.baseline_diff",
            category="visual_candidate",
            title=f"Visual diff {diff_res.diff_percent:.2f}% vs baseline ({curr_obs.viewport})",
            actual=diff_res.reason,
            expected=f"Visual change within {tol:.3f}% tolerance of approved baseline",
            expected_source="approved_baseline",
            suspected_severity="Low",
            confidence_label="candidate",
            evidence_key=diff_key,
        )
        finding_id = fnd.display_id

    session.commit()
    return {
        "observation_id": diff_obs.id,
        "baseline_id": bl.id,
        "comparable": diff_res.comparable,
        "status": diff_res.status,
        "diff_percent": diff_res.diff_percent,
        "changed_pixels": diff_res.changed_pixels,
        "total_pixels": diff_res.total_pixels,
        "dimensions": diff_res.dimensions,
        "reason": diff_res.reason,
        "diff_screenshot_key": diff_key,
        "finding_display_id": finding_id,
    }


def preview_field_matrix(
    session: Session,
    project_id: str,
    *,
    field_name: str,
    input_type: str = "text",
    required: bool | None = None,
    min_length: int | None = None,
    max_length: int | None = None,
    min_num: int | None = None,
    max_num: int | None = None,
    constraint_source: str = "html_attribute",
) -> list[dict[str, Any]]:
    get_project_or_404(session, project_id)
    cases = generate_field_matrix(
        field_name=field_name.strip() or "field",
        input_type=input_type,
        required=required,
        min_length=min_length,
        max_length=max_length,
        min_num=min_num,
        max_num=max_num,
        constraint_source=constraint_source,
    )
    return serialize_field_matrix(cases)


def execute_field_matrix(
    session: Session,
    settings: Settings,
    project_id: str,
    *,
    environment_id: str,
    url: str,
    field_selector: str,
    field_name: str,
    input_type: str = "text",
    required: bool | None = None,
    min_length: int | None = None,
    max_length: int | None = None,
    min_num: int | None = None,
    max_num: int | None = None,
    constraint_source: str = "html_attribute",
    allow_submit: bool = False,
    reuse_auth_state: bool = False,
) -> dict[str, Any]:
    get_project_or_404(session, project_id)
    if allow_submit:
        raise PolicyDeniedError(
            "Form submission is blocked in field-matrix mode (P3-08). "
            "Use an explicitly approved Workflow for form submission tests.",
            code="submit_not_allowed",
        )
    env, allowed_origins, allowed_paths = _validate_scope(session, project_id, environment_id, url)
    saved_state = (
        auth_state_store.get(project_id, env.id, env_kind=env.kind) if reuse_auth_state else None
    )
    cases = generate_field_matrix(
        field_name=field_name.strip() or "field",
        input_type=input_type,
        required=required,
        min_length=min_length,
        max_length=max_length,
        min_num=min_num,
        max_num=max_num,
        constraint_source=constraint_source,
    )
    try:
        outcomes = run_field_validation_matrix(
            url=url,
            field_selector=field_selector.strip(),
            cases=cases,
            allowed_origins=allowed_origins,
            allowed_paths=allowed_paths,
            allow_submit=False,
            timeout_ms=settings.run_step_timeout_seconds * 1000,
            storage_state=saved_state,
        )
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    obs = Observation(
        project_id=project_id,
        source="field_matrix",
        route=url,
        check_key=f"field:{field_name.strip()}",
        observed_value_json={
            "field_selector": field_selector,
            "input_type": input_type,
            "outcomes": outcomes,
        },
        viewport="1440x900",
    )
    session.add(obs)
    session.flush()

    created_findings: list[str] = []
    counts = {"pass": 0, "fail": 0, "candidate": 0}
    for o in outcomes:
        st = str(o["status"])
        counts[st] = counts.get(st, 0) + 1
        if st == "fail":
            fp = hashlib.sha256(
                f"field.validation|{url}|{field_name}|{o['case_id']}".encode()
            ).hexdigest()[:20]
            fnd, is_new = _upsert_finding(
                session,
                project_id,
                fingerprint=fp,
                observation_id=obs.id,
                rule_id="input.validation_mismatch",
                category="field_validation_candidate",
                title=f"Field '{field_name}' mismatch: {o['label']}",
                actual=(
                    f"Input '{o['input_value']}' yielded checkValidity()={o['actual_valid']} "
                    f"(message: '{o['validation_message']}')."
                ),
                expected=f"Expected valid={o['expected_valid']}",
                expected_source=str(o["expected_source"]),
                suspected_severity="Medium",
                confidence_label="asserted",
            )
            if is_new:
                created_findings.append(fnd.display_id)

    session.commit()
    return {
        "observation_id": obs.id,
        "field_name": field_name,
        "field_selector": field_selector,
        "submitted": False,
        "counts": counts,
        "outcomes": outcomes,
        "findings_created": created_findings,
    }
