"""Phase 6 supervised intelligent testing agent (SRS v2.0 P6-01..P6-10).

Deterministic-first orchestrator connecting Phases 2-5 through explicit policy checks,
canonical plan-hash single-use approvals, finite allowlisted tools, and full audit trails.
Works completely offline with AI_PROVIDER=disabled — never executes arbitrary code or unapproved actions.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import (
    AgentAuditEvent,
    AgentTask,
    Build,
    Environment,
    Finding,
    Observation,
    TestCase,
)
from app.db.repositories import (
    get_project_or_404,
    get_scoped_or_404,
    next_display_id,
    record_audit_event,
)
from app.domain.enums import ConflictError, PolicyDeniedError, ValidationError
from app.domain.time_utils import utc_now
from app.runners.api import execute_api_request
from app.runners.policy_adapter import extract_origin, is_url_in_scope, validate_browser_environment
from app.services.inspections_service import execute_field_matrix, run_project_ui_scan
from app.services.reporting_service import (
    create_bug_draft_from_finding,
    generate_qa_report,
)

MAX_AGENT_STEPS = 10
ALLOWED_AGENT_TOOLS = frozenset(
    {
        "scan_text_layout",
        "run_input_matrix",
        "send_api_request",
        "get_observations",
        "draft_bug",
        "create_report",
        "regression_recommend",
    }
)
EXTERNAL_TOOLS = frozenset({"scan_text_layout", "run_input_matrix", "send_api_request"})


def _compute_agent_plan_hash(
    *,
    project_id: str,
    environment_id: str | None,
    build_id: str | None,
    steps: list[dict[str, Any]],
) -> str:
    canonical = {
        "project_id": project_id,
        "environment_id": environment_id or "",
        "build_id": build_id or "",
        "steps": steps,
    }
    raw = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _log_audit(
    session: Session,
    project_id: str,
    task_id: str,
    event_type: str,
    *,
    tool_name: str = "",
    status: str = "ok",
    details: dict[str, Any] | None = None,
) -> None:
    session.add(
        AgentAuditEvent(
            project_id=project_id,
            agent_task_id=task_id,
            event_type=event_type,
            tool_name=tool_name,
            status=status,
            details_json=details or {},
        )
    )


def parse_task_intent(prompt_text: str) -> dict[str, Any]:
    """Deterministic intent parser using word boundaries (no Ollama required)."""
    low = prompt_text.lower()
    # Strip phrase 'bug report' / 'defect report' before checking standalone report keywords
    report_text = re.sub(r"\b(bug|defect)\s+reports?\b", "", low)

    def _has(pattern: str, text: str = low) -> bool:
        return re.search(pattern, text) is not None

    actions: list[str] = []
    if _has(r"\b(ui|labels?|text|layout|overflow|responsive|visual|characters?)\b"):
        actions.append("ui_text_scan")
    if _has(r"\b(inputs?|boundary|validation|validate|forms?)\b") or (
        _has(r"\bfields?\b") and not _has(r"\bjson\s+fields?\b")
    ):
        actions.append("input_validation")
    if _has(r"\b(api|endpoints?|status|json|failed\s+requests?|requests?)\b"):
        actions.append("api_check")
    if _has(r"\b(bugs?|defects?)\b"):
        actions.append("draft_bug")
    if _has(r"\b(reports?|summary|daily|weekly)\b", report_text):
        actions.append("report")
    if _has(r"\b(regression|regressions|recommend|impact|retest|changed)\b"):
        actions.append("regression")
    if not actions:
        actions.append("clarify")

    task_type = "mixed_qa" if len(actions) > 1 else actions[0]
    return {
        "task_type": task_type,
        "requested_actions": actions,
        "parser_mode": "deterministic",
        "requires_external_access": any(
            a in {"ui_text_scan", "input_validation", "api_check"} for a in actions
        ),
    }


def _validate_steps(
    steps: list[dict[str, Any]],
    *,
    env: Environment | None,
) -> list[dict[str, Any]]:
    if len(steps) > MAX_AGENT_STEPS:
        raise ValidationError(f"Agent plan exceeds maximum cap of {MAX_AGENT_STEPS} steps.")

    clean_steps: list[dict[str, Any]] = []
    for idx, step in enumerate(steps):
        if not isinstance(step, dict):
            raise ValidationError(f"Step {idx + 1} must be an object.")
        tool = str(step.get("tool") or "").strip()
        if tool not in ALLOWED_AGENT_TOOLS:
            raise PolicyDeniedError(
                f"Tool '{tool}' is not in the allowlisted agent tool catalog.",
                code="unknown_agent_tool",
            )
        raw_args = step.get("args")
        args: dict[str, Any] = raw_args if isinstance(raw_args, dict) else {}
        if tool in EXTERNAL_TOOLS:
            if env is None:
                raise PolicyDeniedError(
                    f"Tool '{tool}' requires an approved non-production environment.",
                    code="missing_environment",
                )
            origin = validate_browser_environment(
                env.kind, env.base_url, env.allowed_paths_json or None
            )
            allowed_origins = list(
                {origin, *[extract_origin(o) for o in (env.allowed_origins_json or [])]}
            )
            if tool in {"scan_text_layout", "run_input_matrix"}:
                url = str(args.get("url") or "")
                if not url or not is_url_in_scope(
                    url,
                    allowed_origins=allowed_origins,
                    allowed_paths=env.allowed_paths_json or None,
                ):
                    raise PolicyDeniedError(
                        f"Step {idx + 1} ({tool}) URL is missing or outside approved environment scope.",
                        code="out_of_scope_url",
                    )
            elif tool == "send_api_request":
                method = str(args.get("method") or "GET").upper().strip()
                path = str(args.get("path") or "")
                if method not in {"GET", "HEAD"}:
                    raise PolicyDeniedError(
                        f"Agent API tool permits read-only GET/HEAD only (got '{method}'). Use API Lab for mutations.",
                        code="mutation_denied",
                    )
                if not path.startswith("/") or ".." in path or "://" in path:
                    raise PolicyDeniedError(
                        f"Step {idx + 1} API path must be a relative path starting with '/'.",
                        code="invalid_api_path",
                    )
        clean_steps.append(
            {
                "step_no": idx + 1,
                "tool": tool,
                "args": args,
                "expected_source": str(step.get("expected_source") or "observation_only"),
                "risk": "read_only_external" if tool in EXTERNAL_TOOLS else "local_only",
            }
        )
    return clean_steps


def create_agent_task_and_plan(
    session: Session,
    project_id: str,
    *,
    prompt_text: str,
    environment_id: str | None = None,
    build_id: str | None = None,
    target_url: str | None = None,
    api_path: str | None = None,
    proposed_steps: list[dict[str, Any]] | None = None,
) -> AgentTask:
    """Parse natural-language request into intent + validated finite plan (NO execution!)."""
    get_project_or_404(session, project_id)
    clean_prompt = prompt_text.strip()
    if len(clean_prompt) < 3:
        raise ValidationError("Task prompt must be at least 3 characters.")

    intent = parse_task_intent(clean_prompt)
    env: Environment | None = None
    questions: list[str] = []

    if environment_id:
        env = get_scoped_or_404(session, Environment, project_id, environment_id, "Environment")
        validate_browser_environment(env.kind, env.base_url, env.allowed_paths_json or None)
    if build_id:
        get_scoped_or_404(session, Build, project_id, build_id, "Build")

    steps: list[dict[str, Any]] = []
    if proposed_steps is not None:
        steps = _validate_steps(proposed_steps, env=env)
        state = "Validated" if steps else "Needs Information"
        if not steps:
            questions.append("No executable steps provided; specify desired checks.")
    else:
        # Auto-propose conservative deterministic plan from parsed intent
        if intent["requires_external_access"] and env is None:
            questions.append(
                "Select an authorized non-production environment before planning external checks."
            )
        if "ui_text_scan" in intent["requested_actions"] and env is not None:
            if target_url:
                steps.append(
                    {
                        "tool": "scan_text_layout",
                        "args": {"url": target_url.strip(), "viewports": [[1440, 900], [390, 844]]},
                        "expected_source": "deterministic_rules",
                    }
                )
            else:
                questions.append("Specify the approved target page URL to scan for UI/text issues.")
        if "api_check" in intent["requested_actions"] and env is not None:
            if api_path:
                steps.append(
                    {
                        "tool": "send_api_request",
                        "args": {"method": "GET", "path": api_path.strip(), "assertions": []},
                        "expected_source": "observation_only",
                    }
                )
            else:
                questions.append(
                    "Specify the approved relative API path (e.g. /api/orders/sample)."
                )
        if "regression" in intent["requested_actions"]:
            steps.append(
                {
                    "tool": "regression_recommend",
                    "args": {},
                    "expected_source": "project_traceability",
                }
            )
        if "report" in intent["requested_actions"]:
            today_iso = date.today().isoformat()
            steps.append(
                {
                    "tool": "create_report",
                    "args": {
                        "start_date": today_iso,
                        "end_date": today_iso,
                        "timezone": "Asia/Kolkata",
                    },
                    "expected_source": "database_records",
                }
            )
        if "clarify" in intent["requested_actions"] and not steps:
            questions.append(
                "Clarify the testing goal (UI/text scan, field check, API check, regression, or report)."
            )

        if questions and not steps:
            state = "Needs Information"
        elif steps:
            steps = _validate_steps(steps, env=env)
            state = "Needs Information" if questions else "Validated"
        else:
            state = "Needs Information"

    plan_hash = (
        _compute_agent_plan_hash(
            project_id=project_id,
            environment_id=env.id if env else None,
            build_id=build_id,
            steps=steps,
        )
        if steps
        else ""
    )

    display_id = next_display_id(session, project_id, "agent_task", "AGT")
    task = AgentTask(
        project_id=project_id,
        display_id=display_id,
        environment_id=env.id if env else None,
        build_id=build_id,
        prompt_text=clean_prompt,
        intent_json=intent,
        state=state,
        plan_json=steps,
        plan_hash=plan_hash,
        unresolved_questions_json=questions,
        version=1,
    )
    session.add(task)
    session.flush()
    _log_audit(
        session,
        project_id,
        task.id,
        "plan_proposed",
        status=state,
        details={
            "steps_count": len(steps),
            "questions_count": len(questions),
            "plan_hash": plan_hash,
        },
    )
    record_audit_event(
        session,
        project_id=project_id,
        event_type="agent_plan_proposed",
        object_type="agent_task",
        object_id=task.id,
        details={"display_id": display_id, "state": state, "steps": len(steps)},
    )
    session.commit()
    session.refresh(task)
    return task


def approve_agent_task(
    session: Session,
    settings: Settings,
    project_id: str,
    task_id: str,
    *,
    expected_plan_hash: str,
) -> AgentTask:
    task = get_scoped_or_404(session, AgentTask, project_id, task_id, "Agent task")
    if task.state != "Validated" or not task.plan_json:
        raise ConflictError(f"Task in state '{task.state}' cannot be approved (must be Validated).")
    recomputed = _compute_agent_plan_hash(
        project_id=project_id,
        environment_id=task.environment_id,
        build_id=task.build_id,
        steps=task.plan_json,
    )
    if expected_plan_hash != task.plan_hash or recomputed != task.plan_hash:
        raise PolicyDeniedError(
            "Plan hash mismatch. Review the updated plan and re-approve.",
            code="plan_hash_mismatch",
        )
    now = utc_now()
    task.approved_plan_hash = task.plan_hash
    task.approved_at = now
    task.approval_expires_at = now + timedelta(minutes=settings.approval_ttl_minutes)
    task.approval_consumed_at = None
    task.state = "Approved"
    task.version += 1
    task.updated_at = now
    _log_audit(session, project_id, task.id, "plan_approved", details={"plan_hash": task.plan_hash})
    session.commit()
    session.refresh(task)
    return task


def cancel_agent_task(session: Session, project_id: str, task_id: str) -> AgentTask:
    task = get_scoped_or_404(session, AgentTask, project_id, task_id, "Agent task")
    if task.state in {"Completed", "Canceled"}:
        return task
    task.state = "Canceled"
    task.version += 1
    task.updated_at = utc_now()
    _log_audit(session, project_id, task.id, "task_canceled", status="canceled")
    session.commit()
    session.refresh(task)
    return task


def get_regression_recommendations(session: Session, project_id: str) -> dict[str, Any]:
    """Deterministic change-impact & regression recommendations (P6-05, P6-07, never auto-runs)."""
    get_project_or_404(session, project_id)
    findings = list(
        session.execute(
            select(Finding)
            .where(
                Finding.project_id == project_id,
                Finding.status.in_(["NEW", "NEEDS_REVIEW", "CONFIRMED"]),
            )
            .order_by(Finding.created_at.desc())
            .limit(20)
        )
        .scalars()
        .all()
    )
    cases = list(
        session.execute(
            select(TestCase)
            .where(TestCase.project_id == project_id, TestCase.archived_at.is_(None))
            .order_by(TestCase.updated_at.desc())
            .limit(20)
        )
        .scalars()
        .all()
    )
    recs: list[dict[str, Any]] = []
    for f in findings[:10]:
        recs.append(
            {
                "kind": "retest_finding",
                "target_id": f.display_id,
                "title": f"Verify / retest: {f.title[:120]}",
                "reason": f"Open {f.status} finding ({f.rule_id}).",
                "source_ids": [f.display_id],
                "requires_approval": True,
                "auto_run": False,
            }
        )
    for tc in cases[:5]:
        recs.append(
            {
                "kind": "regression_case",
                "target_id": tc.display_id,
                "title": f"Regression candidate: {tc.display_id}",
                "reason": "Saved project test case; approve run against target build (not assumed passed).",
                "source_ids": [tc.display_id],
                "requires_approval": True,
                "auto_run": False,
            }
        )
    return {
        "recommendations": recs,
        "auto_run": False,
        "note": "Recommendations are advisory only and never claim untested areas passed.",
    }


def execute_agent_task(
    session: Session,
    settings: Settings,
    project_id: str,
    task_id: str,
) -> AgentTask:
    """Execute an approved bounded plan sequentially through Phase 3-5 services."""
    task = get_scoped_or_404(session, AgentTask, project_id, task_id, "Agent task")
    if task.state != "Approved":
        raise PolicyDeniedError(
            f"Agent task must be Approved before execution (current state: {task.state}).",
            code="approval_required",
        )
    if task.approval_consumed_at is not None:
        raise PolicyDeniedError("Single-use approval already consumed.", code="approval_consumed")
    now = utc_now()
    exp = task.approval_expires_at
    if exp is not None and exp.tzinfo is None:
        exp = exp.replace(tzinfo=now.tzinfo)
    if exp is None or now > exp:
        raise PolicyDeniedError(
            "Approval has expired. Re-approve before executing.", code="approval_expired"
        )

    recomputed = _compute_agent_plan_hash(
        project_id=project_id,
        environment_id=task.environment_id,
        build_id=task.build_id,
        steps=task.plan_json,
    )
    if recomputed != task.approved_plan_hash or task.plan_hash != task.approved_plan_hash:
        raise PolicyDeniedError(
            "Plan changed after approval. Re-approve required.", code="plan_hash_mismatch"
        )

    env: Environment | None = None
    if task.environment_id:
        env = get_scoped_or_404(
            session, Environment, project_id, task.environment_id, "Environment"
        )
        validate_browser_environment(env.kind, env.base_url, env.allowed_paths_json or None)

    # Atomically consume single-use approval BEFORE executing any tool (race-safe!).
    consumed_res: CursorResult[Any] = session.execute(  # type: ignore[assignment]
        update(AgentTask)
        .where(
            AgentTask.id == task.id,
            AgentTask.project_id == project_id,
            AgentTask.approval_consumed_at.is_(None),
            AgentTask.state == "Approved",
        )
        .values(approval_consumed_at=now, state="Running", updated_at=now)
    )
    if consumed_res.rowcount != 1:
        session.rollback()
        raise PolicyDeniedError("Single-use approval already consumed.", code="approval_consumed")
    session.commit()
    session.refresh(task)

    exec_log: list[dict[str, Any]] = []
    observed_facts: list[str] = []
    asserted_outcomes: list[str] = []
    obs_ids: list[str] = []
    blocked = False

    for step in task.plan_json:
        # Honor cancellation before each step
        session.refresh(task)
        if task.state == "Canceled":
            _log_audit(
                session, project_id, task.id, "execution_stopped_canceled", status="canceled"
            )
            break

        tool = str(step["tool"])
        args = dict(step.get("args") or {})
        try:
            if tool == "scan_text_layout":
                if env is None:
                    raise PolicyDeniedError("Environment required for scan_text_layout.")
                vps_raw = args.get("viewports") or [[1440, 900]]
                vps = [(int(v[0]), int(v[1])) for v in vps_raw if len(v) == 2]
                res = run_project_ui_scan(
                    session,
                    settings,
                    project_id,
                    environment_id=env.id,
                    url=str(args["url"]),
                    viewports=vps,
                )
                step_obs = [s["observation_id"] for s in res["scans"]]
                obs_ids.extend(step_obs)
                observed_facts.append(
                    f"Scanned {args['url']} across {len(res['scans'])} viewport(s): "
                    f"{res['total_findings_created']} new finding(s), {res['total_findings_deduplicated']} deduplicated."
                )
                entry = {
                    "step_no": step["step_no"],
                    "tool": tool,
                    "status": "ok",
                    "observation_ids": step_obs,
                }
            elif tool == "run_input_matrix":
                if env is None:
                    raise PolicyDeniedError("Environment required for run_input_matrix.")
                res_inp = execute_field_matrix(
                    session,
                    settings,
                    project_id,
                    environment_id=env.id,
                    url=str(args["url"]),
                    field_selector=str(args["field_selector"]),
                    field_name=str(args.get("field_name") or "field"),
                    input_type=str(args.get("input_type") or "text"),
                    required=args.get("required"),
                    min_length=args.get("min_length"),
                    max_length=args.get("max_length"),
                    allow_submit=False,
                )
                obs_ids.append(res_inp["observation_id"])
                asserted_outcomes.append(
                    f"Field '{args.get('field_name', 'field')}' non-submitting matrix: {res_inp['counts']}."
                )
                entry = {
                    "step_no": step["step_no"],
                    "tool": tool,
                    "status": "ok",
                    "counts": res_inp["counts"],
                }
            elif tool == "send_api_request":
                if env is None:
                    raise PolicyDeniedError("Environment required for send_api_request.")
                origin = validate_browser_environment(
                    env.kind, env.base_url, env.allowed_paths_json or None
                )
                allowed_origins = list(
                    {origin, *[extract_origin(o) for o in (env.allowed_origins_json or [])]}
                )
                api_res = execute_api_request(
                    base_origin=origin,
                    allowed_origins=allowed_origins,
                    allowed_paths=env.allowed_paths_json or None,
                    method=str(args.get("method") or "GET"),
                    path=str(args["path"]),
                    assertions=list(args.get("assertions") or []),
                    allow_mutations=False,
                    timeout_s=float(settings.run_step_timeout_seconds),
                )
                obs = Observation(
                    project_id=project_id,
                    build_id=task.build_id,
                    source="api",
                    route=f"{api_res.method} {api_res.resolved_path}",
                    check_key=task.display_id,
                    observed_value_json={
                        "status_code": api_res.status_code,
                        "elapsed_ms": api_res.elapsed_ms,
                        "outcome": api_res.outcome,
                    },
                    viewport="",
                )
                session.add(obs)
                session.flush()
                obs_ids.append(obs.id)
                asserted_outcomes.append(
                    f"API {api_res.method} {api_res.resolved_path} -> HTTP {api_res.status_code} ({api_res.elapsed_ms}ms) [{api_res.outcome.upper()}]."
                )
                entry = {
                    "step_no": step["step_no"],
                    "tool": tool,
                    "status": api_res.outcome,
                    "status_code": api_res.status_code,
                    "observation_ids": [obs.id],
                }
            elif tool == "get_observations":
                rows = list(
                    session.execute(
                        select(Observation)
                        .where(Observation.project_id == project_id)
                        .order_by(Observation.created_at.desc())
                        .limit(10)
                    )
                    .scalars()
                    .all()
                )
                observed_facts.append(f"Retrieved {len(rows)} recent project observation(s).")
                entry = {
                    "step_no": step["step_no"],
                    "tool": tool,
                    "status": "ok",
                    "count": len(rows),
                }
            elif tool == "draft_bug":
                fid = str(args["finding_id"])
                bug = create_bug_draft_from_finding(session, project_id, fid)
                observed_facts.append(
                    f"Drafted bug {bug['display_id']} from finding {fid} (status=Draft, unconfirmed)."
                )
                entry = {
                    "step_no": step["step_no"],
                    "tool": tool,
                    "status": "ok",
                    "bug_display_id": bug["display_id"],
                }
            elif tool == "regression_recommend":
                recs = get_regression_recommendations(session, project_id)
                observed_facts.append(
                    f"Generated {len(recs['recommendations'])} advisory regression recommendation(s) (auto_run=False)."
                )
                entry = {
                    "step_no": step["step_no"],
                    "tool": tool,
                    "status": "ok",
                    "count": len(recs["recommendations"]),
                }
            elif tool == "create_report":
                sd = date.fromisoformat(str(args.get("start_date") or date.today().isoformat()))
                ed = date.fromisoformat(str(args.get("end_date") or date.today().isoformat()))
                tz = str(args.get("timezone") or "Asia/Kolkata")
                rep = generate_qa_report(
                    session, project_id, start_date=sd, end_date=ed, tz_name=tz
                )
                observed_facts.append(
                    f"Generated QA report for {sd.isoformat()}..{ed.isoformat()} ({rep['findings_count']} finding(s) in period)."
                )
                entry = {
                    "step_no": step["step_no"],
                    "tool": tool,
                    "status": "ok",
                    "report_period": f"{sd}..{ed}",
                }
            else:
                raise PolicyDeniedError(f"Unsupported tool '{tool}'.")

            exec_log.append(entry)
            _log_audit(
                session,
                project_id,
                task.id,
                "tool_executed",
                tool_name=tool,
                status=entry["status"],
                details=entry,
            )
        except Exception as exc:
            blocked = True
            err_entry = {
                "step_no": step["step_no"],
                "tool": tool,
                "status": "blocked",
                "error_type": type(exc).__name__,
                "error": str(exc)[:300],
            }
            exec_log.append(err_entry)
            _log_audit(
                session,
                project_id,
                task.id,
                "tool_blocked",
                tool_name=tool,
                status="blocked",
                details=err_entry,
            )
            break

    task.execution_log_json = exec_log
    task.summary_json = {
        "observed_facts": observed_facts,
        "asserted_outcomes": asserted_outcomes,
        "hypotheses_unverified": [],
        "source_observation_ids": sorted(set(obs_ids)),
        "auto_confirmed_bugs": False,
        "ai_required": False,
    }
    if task.state != "Canceled":
        task.state = "Blocked" if blocked else "Completed"
    task.version += 1
    task.updated_at = utc_now()
    session.commit()
    session.refresh(task)
    return task


def list_agent_tasks(session: Session, project_id: str) -> list[AgentTask]:
    get_project_or_404(session, project_id)
    return list(
        session.execute(
            select(AgentTask)
            .where(AgentTask.project_id == project_id)
            .order_by(AgentTask.created_at.desc())
            .limit(50)
        )
        .scalars()
        .all()
    )


def get_agent_audit_events(
    session: Session, project_id: str, task_id: str
) -> list[AgentAuditEvent]:
    get_scoped_or_404(session, AgentTask, project_id, task_id, "Agent task")
    return list(
        session.execute(
            select(AgentAuditEvent)
            .where(
                AgentAuditEvent.project_id == project_id, AgentAuditEvent.agent_task_id == task_id
            )
            .order_by(AgentAuditEvent.created_at.asc())
        )
        .scalars()
        .all()
    )


def export_agent_plan_review_artifact(session: Session, project_id: str, task_id: str) -> str:
    """Export review-only Python plan documentation (never executed by TestPilot AI)."""
    task = get_scoped_or_404(session, AgentTask, project_id, task_id, "Agent task")
    lines = [
        '"""',
        f"TestPilot AI — REVIEW-ONLY / UNVERIFIED Agent Plan ({task.display_id})",
        f"State: {task.state} | Plan Hash: {task.plan_hash}",
        "DO NOT execute automatically without reviewing target authorization and assertions.",
        '"""',
        "",
        f"PLAN_STEPS = {json.dumps(task.plan_json, indent=2)}",
        "",
    ]
    return "\n".join(lines)
