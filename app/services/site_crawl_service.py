"""Supervised read-only site crawl service (auto-navigate & audit after manual login)."""

from __future__ import annotations

import hashlib
from typing import Any

from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import BrowserSession, Environment, Observation
from app.db.repositories import (
    get_project_or_404,
    get_scoped_or_404,
    record_audit_event,
)
from app.domain.enums import PolicyDeniedError, ValidationError
from app.evidence.storage import write_bytes_atomic
from app.inspections.accessibility import AUTOMATED_A11Y_DISCLAIMER, run_a11y_rules
from app.inspections.taxonomy import (
    classify_rule_to_category,
    normalize_confidence,
    normalize_severity,
)
from app.inspections.text_rules import run_text_rules
from app.inspections.ui_rules import run_layout_rules
from app.policy.memory import enforce_memory_safeguard
from app.runners.auth_state_store import auth_state_store
from app.runners.policy_adapter import (
    extract_origin,
    is_url_in_scope,
    validate_browser_environment,
)
from app.runners.session_manager import session_manager
from app.runners.site_crawler import MAX_CRAWL_PAGES_HARD, run_read_only_site_crawl
from app.services.inspections_service import (
    _is_suppressed_by_exceptions,
    _upsert_finding,
    list_rule_exceptions,
)


def _emergency_cleanup() -> None:
    session_manager.stop_all()
    auth_state_store.clear_all()


def run_supervised_site_crawl(
    session: Session,
    settings: Settings,
    project_id: str,
    *,
    environment_id: str,
    start_url: str | None = None,
    max_pages: int = 8,
    viewport_width: int = 1440,
    viewport_height: int = 900,
    reuse_auth_state: bool = True,
    scope_confirmed: bool = False,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Crawl approved non-production paths read-only and log candidate findings for review."""
    get_project_or_404(session, project_id)
    if not scope_confirmed:
        raise PolicyDeniedError(
            "Explicit confirmation is required before starting a read-only site crawl."
        )
    env = get_scoped_or_404(session, Environment, project_id, environment_id, "Environment")
    origin = validate_browser_environment(env.kind, env.base_url, env.allowed_paths_json or None)
    allowed_origins = list({origin, *[extract_origin(o) for o in (env.allowed_origins_json or [])]})
    allowed_paths = list(env.allowed_paths_json) if env.allowed_paths_json else None

    target_start = (start_url or env.base_url).strip()
    login_session_closed = False
    if session_id:
        bs = get_scoped_or_404(session, BrowserSession, project_id, session_id, "Browser session")
        if bs.environment_id != env.id:
            raise PolicyDeniedError(
                "Browser session belongs to a different environment and cannot be reused here.",
                code="cross_environment_session_denied",
            )
        live = session_manager.get(bs.id, project_id)
        if live is not None:
            if not start_url and live.current_url:
                target_start = live.current_url
            if reuse_auth_state:
                # Refresh in-memory auth state directly from active session (zero extra click!)
                state_snap = live.call("export_storage_state")
                auth_state_store.save(
                    project_id,
                    env.id,
                    state_snap,
                    env_kind=env.kind,
                    ttl_seconds=settings.auth_state_ttl_seconds,
                )
            # Enforce NFR-03 single-browser rule: release the login Chromium RAM BEFORE
            # launching the headless crawl context (prevents dual-browser OOM/95% shutdown!).
            session_manager.stop(session_id=bs.id, project_id=project_id)
            bs.state = "stopped"
            from app.domain.time_utils import utc_now

            now_ts = utc_now()
            bs.ended_at = now_ts
            bs.heartbeat_at = now_ts
            session.commit()
            login_session_closed = True

    if not is_url_in_scope(
        target_start, allowed_origins=allowed_origins, allowed_paths=allowed_paths
    ):
        raise PolicyDeniedError(
            "Crawl start URL is outside the approved environment scope.",
            code="out_of_scope_url",
        )

    limit = max(1, min(MAX_CRAWL_PAGES_HARD, int(max_pages)))
    if not (320 <= viewport_width <= 2560 and 320 <= viewport_height <= 2560):
        raise ValidationError("Viewport must be between 320 and 2560 px.")

    warn_pct, susp_pct, shut_pct = settings.effective_memory_thresholds()

    def _mem_guard() -> None:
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

    _mem_guard()
    saved_state = (
        auth_state_store.get(project_id, env.id, env_kind=env.kind) if reuse_auth_state else None
    )
    db_exceptions = list_rule_exceptions(session, project_id)
    merged_allowlist = [
        exc.pattern for exc in db_exceptions if exc.rule_id in {"*", "text.*", "text.allowlist"}
    ]

    try:
        crawl_res = run_read_only_site_crawl(
            start_url=target_start,
            allowed_origins=allowed_origins,
            allowed_paths=allowed_paths,
            storage_state=saved_state,
            max_pages=limit,
            viewport=(viewport_width, viewport_height),
            timeout_ms=settings.run_step_timeout_seconds * 1000,
            mask_sensitive=settings.screenshot_mask_sensitive,
            mask_selectors=settings.effective_screenshot_mask_selectors(),
            mask_color=settings.screenshot_mask_color,
            per_page_guard=_mem_guard,
        )
    except ValueError as exc:
        raise PolicyDeniedError(str(exc), code="out_of_scope_url") from exc

    pages_summary: list[dict[str, Any]] = []
    total_created = 0
    total_dedup = 0

    for page_data in crawl_res["pages"]:
        route = str(page_data["route"])
        viewport_str = str(page_data["viewport"])
        shot_bytes = page_data.get("screenshot_bytes") or b""
        shot_key: str | None = None
        shot_sha: str | None = None
        if shot_bytes:
            shot_key, shot_sha = write_bytes_atomic(
                settings.attachments_dir, project_id, "png", shot_bytes
            )

        text_cands = [
            tc
            for tc in run_text_rules(
                page_data.get("text_items") or [],
                route=route,
                allowlisted_terms=merged_allowlist,
            )
            if not _is_suppressed_by_exceptions(db_exceptions, tc.rule_id, tc.excerpt)
        ]
        layout_cands = [
            lc
            for lc in run_layout_rules(page_data.get("layout") or {}, route=route)
            if not _is_suppressed_by_exceptions(
                db_exceptions, lc.rule_id, f"{lc.title} {lc.actual}"
            )
        ]
        a11y_cands = [
            ac
            for ac in run_a11y_rules(page_data.get("a11y") or {}, route=route)
            if not _is_suppressed_by_exceptions(
                db_exceptions, ac.rule_id, f"{ac.title} {ac.actual}"
            )
        ]
        err_events = [
            ev
            for ev in (page_data.get("events") or [])
            if ev.get("kind") in {"console_error", "page_error", "network_error"}
        ]

        obs = Observation(
            project_id=project_id,
            session_id=session_id,
            build_id=None,
            source="site_crawl",
            route=route,
            check_key="read_only_site_crawl",
            observed_value_json={
                "title": page_data.get("title", ""),
                "status_code": page_data.get("status_code"),
                "text_findings_count": len(text_cands),
                "layout_findings_count": len(layout_cands),
                "a11y_findings_count": len(a11y_cands),
                "a11y_disclaimer": AUTOMATED_A11Y_DISCLAIMER,
                "events_count": len(page_data.get("events") or []),
                "masked_elements_count": page_data.get("masked_elements_count", 0),
                "error": page_data.get("error", ""),
            },
            viewport=viewport_str,
            screenshot_key=shot_key,
            screenshot_sha256=shot_sha,
        )
        session.add(obs)
        session.flush()

        p_created = 0
        p_dedup = 0
        for tc in text_cands:
            _, is_new = _upsert_finding(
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
                p_created += 1
            else:
                p_dedup += 1

        for lc in layout_cands:
            _, is_new = _upsert_finding(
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
                p_created += 1
            else:
                p_dedup += 1

        for ac in a11y_cands:
            _, is_new = _upsert_finding(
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
                p_created += 1
            else:
                p_dedup += 1

        for ev in err_events:
            fp = hashlib.sha256(
                f"crawl.{ev.get('kind')}|{route}|{str(ev.get('message', ''))[:80]}".encode()
            ).hexdigest()[:20]
            _, is_new = _upsert_finding(
                session,
                project_id,
                fingerprint=fp,
                observation_id=obs.id,
                rule_id=f"browser.{ev.get('kind')}",
                category="observed_error",
                title=f"{str(ev.get('kind', '')).replace('_', ' ').title()}: {str(ev.get('message', ''))[:100]}",
                actual=f"{ev.get('message')} at {ev.get('route')}",
                expected=None,
                expected_source=None,
                suspected_severity="Medium",
                confidence_label="observed",
                evidence_key=shot_key,
                rationale="Runtime browser error captured automatically during read-only crawl.",
                repro_steps=[
                    f"Open '{route}' while authenticated.",
                    "Observe browser console/network log.",
                ],
            )
            if is_new:
                p_created += 1
            else:
                p_dedup += 1

        total_created += p_created
        total_dedup += p_dedup
        pages_summary.append(
            {
                "route": route,
                "status_code": page_data.get("status_code"),
                "title": page_data.get("title", ""),
                "text_findings": len(text_cands),
                "layout_findings": len(layout_cands),
                "a11y_findings": len(a11y_cands),
                "error_events": len(err_events),
                "findings_created": p_created,
                "screenshot_key": shot_key,
                "error": page_data.get("error", ""),
            }
        )

    record_audit_event(
        session,
        project_id=project_id,
        event_type="site_crawl_completed",
        object_type="environment",
        object_id=env.id,
        details={
            "pages_visited": len(pages_summary),
            "findings_created": total_created,
            "findings_deduplicated": total_dedup,
            "stopped_reason": crawl_res["stopped_reason"],
            "skipped_count": len(crawl_res["skipped_links"]),
        },
    )
    session.commit()
    return {
        "pages_visited": len(pages_summary),
        "pages": pages_summary,
        "skipped_links": crawl_res["skipped_links"],
        "skipped_links_count": len(crawl_res["skipped_links"]),
        "total_findings_created": total_created,
        "total_findings_deduplicated": total_dedup,
        "stopped_reason": crawl_res["stopped_reason"],
        "a11y_disclaimer": AUTOMATED_A11Y_DISCLAIMER,
        "login_session_closed": login_session_closed,
    }
