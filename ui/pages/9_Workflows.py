"""Workflows — No-JSON Visual Builder, Form Discovery, Traceability & Replay (P0 + P1)."""

from __future__ import annotations

import json
from copy import deepcopy
from typing import Any

import streamlit as st
from ui.api_client import ApiClientError, get_client, render_sidebar_project_selector
from ui.workflow_builder_helpers import (
    ACTION_LABELS,
    LOCATOR_ACTIONS,
    SUPPORTED_HTTP_METHODS,
    SUPPORTED_LOCATOR_STRATEGIES,
    SUPPORTED_PRESS_KEYS,
    SUPPORTED_WEB_ACTIONS,
    build_plan_from_steps,
    default_step,
    flatten_discovered_elements,
    step_add,
    step_duplicate,
    step_move_down,
    step_move_up,
    step_remove,
    step_summary_label,
    validate_plan_dict,
)

SAMPLE_PLAN: dict[str, Any] = {
    "schema_version": 1,
    "adapter": "web",
    "name": "View order details",
    "allow_mutations": False,
    "steps": [
        {"action": "navigate", "path": "/orders"},
        {"action": "click", "locator": {"by": "role", "role": "link", "value": "Sample order"}},
        {
            "action": "assert_visible",
            "locator": {"by": "role", "role": "heading", "value": "Order details"},
        },
    ],
}

st.set_page_config(page_title="Workflows — TestPilot AI", layout="wide")
client = get_client()
active_project = render_sidebar_project_selector(client)
st.title("Workflows & Approved Replay")
st.caption(
    "Deterministic functional workflow builder (AI disabled compatible). "
    "Link Requirement → Test Case → Workflow → Run → Finding → Bug Report."
)

try:
    cap = client.get("/browser/capability").get("data", {})
except ApiClientError as exc:
    st.error(exc.message)
    st.stop()

if not cap.get("enabled"):
    st.warning("Phase 2 is disabled. Set `ENABLE_BROWSER=true` in `.env` to enable Workflows.")
    st.stop()
if active_project is None:
    st.info("Create or select a project first in Project Settings.")
    st.stop()

pid = active_project["id"]
try:
    envs = client.get(f"/projects/{pid}/environments").get("data", [])
    workflows = client.get(f"/projects/{pid}/workflows").get("data", [])
    runs = client.get(f"/projects/{pid}/workflow-runs").get("data", [])
    requirements = client.get(f"/projects/{pid}/requirements").get("data", [])
    cases = client.get(f"/projects/{pid}/cases").get("data", [])
except ApiClientError as exc:
    st.error(exc.message)
    st.stop()

env_map = {f"{e['name']} ({e['base_url']})": e["id"] for e in envs}
req_options: dict[str, str | None] = {"(None)": None}
for r in requirements:
    req_options[f"{r['display_id']} — {str(r.get('title', ''))[:60]}"] = r["id"]
case_options: dict[str, str | None] = {"(None)": None}
for c in cases:
    case_options[f"{c['display_id']} — {str(c.get('title', ''))[:60]}"] = c["id"]

# Initialize per-project builder session state
state_prefix = f"wfb_{pid[:8]}"
steps_key = f"{state_prefix}_steps"
title_key = f"{state_prefix}_title"
editing_wf_key = f"{state_prefix}_editing_wf"
discovered_key = f"{state_prefix}_discovered"
questions_key = f"{state_prefix}_questions"

if steps_key not in st.session_state:
    st.session_state[steps_key] = [default_step("navigate")]
if title_key not in st.session_state:
    st.session_state[title_key] = "New functional workflow"
if questions_key not in st.session_state:
    st.session_state[questions_key] = []

# ---- Read-Only Form Discovery ----
with st.expander("Discover Forms & Elements (Read-Only, Zero Submissions)", expanded=False):
    st.info(
        "Inspects visible `<form>` fields, labels, constraints, options, and buttons without "
        "filling or submitting anything. Draft suggestions always require human review and approval."
    )
    if not env_map:
        st.caption("Add a local or staging environment in Project Settings first.")
    else:
        dc1, dc2, dc3 = st.columns([2, 3, 1])
        disc_env_lbl = dc1.selectbox(
            "Environment", list(env_map.keys()), key=f"{state_prefix}_disc_env"
        )
        default_env_url = next(
            (e["base_url"] for e in envs if e["id"] == env_map[disc_env_lbl]), ""
        )
        disc_url = dc2.text_input(
            "Page URL (in scope)", value=default_env_url, key=f"{state_prefix}_disc_url"
        )
        disc_reuse = dc3.checkbox("Reuse auth", value=False, key=f"{state_prefix}_disc_reuse")
        if st.button("Discover Forms (Read-Only)", key=f"{state_prefix}_disc_btn"):
            try:
                disc = client.post(
                    f"/projects/{pid}/browser/discover-forms",
                    json_body={
                        "environment_id": env_map[disc_env_lbl],
                        "url": disc_url.strip(),
                        "reuse_auth_state": disc_reuse,
                    },
                    timeout=60.0,
                ).get("data", {})
                st.session_state[discovered_key] = disc
                st.success(
                    f"Discovered {len(disc.get('forms') or [])} form(s) and "
                    f"{len(disc.get('suggested_workflows') or [])} reviewable draft suggestion(s) on `{disc.get('route')}`."
                )
            except ApiClientError as exc:
                st.error(exc.message)

        disc_data = st.session_state.get(discovered_key)
        if disc_data:
            for s_idx, sug in enumerate(disc_data.get("suggested_workflows") or []):
                col_a, col_b = st.columns([4, 1])
                col_a.markdown(
                    f"**{sug['title']}** — {len(sug['plan']['steps'])} step(s) "
                    + ("`(login form)`" if sug.get("is_login_form") else "")
                )
                if col_b.button("Load into Builder", key=f"{state_prefix}_load_sug_{s_idx}"):
                    st.session_state[title_key] = sug["title"]
                    st.session_state[steps_key] = deepcopy(sug["plan"]["steps"])
                    st.session_state[questions_key] = list(sug.get("unresolved_questions") or [])
                    st.session_state.pop(editing_wf_key, None)
                    st.rerun()
                for q in sug.get("unresolved_questions") or []:
                    st.caption(f"• {q}")

discovered_elements = flatten_discovered_elements(st.session_state.get(discovered_key) or {})
elem_display_map = {el["display"]: el["locator"] for el in discovered_elements}

# ---- Visual No-JSON Workflow Builder ----
editing_meta: dict[str, Any] | None = st.session_state.get(editing_wf_key)
builder_heading = (
    f"Editing {editing_meta['display_id']} (rev {editing_meta['revision_no']})"
    if editing_meta
    else "Visual Workflow Builder (No JSON Required)"
)
st.subheader(builder_heading)

top_c1, top_c2, top_c3 = st.columns([3, 2, 2])
wf_title = top_c1.text_input("Workflow Title", key=title_key)
chosen_req_lbl = top_c2.selectbox(
    "Linked Requirement",
    list(req_options.keys()),
    key=f"{state_prefix}_req_sel",
)
chosen_case_lbl = top_c3.selectbox(
    "Linked Test Case",
    list(case_options.keys()),
    key=f"{state_prefix}_case_sel",
)

if st.session_state.get(questions_key):
    with st.expander("Open Questions / Unverified Assumptions", expanded=False):
        for q in st.session_state[questions_key]:
            st.warning(q)

steps: list[dict[str, Any]] = st.session_state[steps_key]

st.markdown("#### Workflow Steps")
for idx, step in enumerate(steps):
    cur_action = str(step.get("action") or "navigate")
    if cur_action not in SUPPORTED_WEB_ACTIONS:
        cur_action = "navigate"
    with st.container(border=True):
        hdr_c, up_c, dn_c, dup_c, del_c = st.columns([6, 1, 1, 1, 1])
        hdr_c.markdown(f"**{step_summary_label(step, idx + 1)}**")
        if up_c.button("↑", key=f"{state_prefix}_up_{idx}", disabled=idx == 0):
            st.session_state[steps_key] = step_move_up(steps, idx)
            st.rerun()
        if dn_c.button("↓", key=f"{state_prefix}_dn_{idx}", disabled=idx >= len(steps) - 1):
            st.session_state[steps_key] = step_move_down(steps, idx)
            st.rerun()
        if dup_c.button("Dup", key=f"{state_prefix}_dup_{idx}"):
            st.session_state[steps_key] = step_duplicate(steps, idx)
            st.rerun()
        if del_c.button("Del", key=f"{state_prefix}_del_{idx}", disabled=len(steps) <= 1):
            st.session_state[steps_key] = step_remove(steps, idx)
            st.rerun()

        r1c1, r1c2 = st.columns([2, 4])
        new_action = r1c1.selectbox(
            "Action",
            SUPPORTED_WEB_ACTIONS,
            index=SUPPORTED_WEB_ACTIONS.index(cur_action),
            format_func=lambda a: f"{ACTION_LABELS.get(a, a)} ({a})",
            key=f"{state_prefix}_act_{idx}",
        )
        if new_action != cur_action:
            steps[idx] = default_step(new_action)
            st.session_state[steps_key] = steps
            st.rerun()

        if new_action == "navigate":
            steps[idx]["path"] = r1c2.text_input(
                "Relative Path (e.g. /orders)",
                value=str(step.get("path") or "/"),
                key=f"{state_prefix}_path_{idx}",
            )
        elif new_action == "reload":
            r1c2.caption("Reloads the current page and verifies scope stays allowed.")
        elif new_action == "assert_url":
            steps[idx]["expected"] = r1c2.text_input(
                "Expected URL substring",
                value=str(step.get("expected") or step.get("path") or ""),
                key=f"{state_prefix}_url_exp_{idx}",
            )
        elif new_action == "assert_network_status":
            nc1, nc2, nc3 = r1c2.columns([1, 2, 1])
            cur_m = str(step.get("http_method") or "POST").upper()
            if cur_m not in SUPPORTED_HTTP_METHODS:
                cur_m = "POST"
            steps[idx]["http_method"] = nc1.selectbox(
                "Method",
                SUPPORTED_HTTP_METHODS,
                index=SUPPORTED_HTTP_METHODS.index(cur_m),
                key=f"{state_prefix}_nm_{idx}",
            )
            steps[idx]["path_pattern"] = nc2.text_input(
                "Path pattern (e.g. /orders/create)",
                value=str(step.get("path_pattern") or "/"),
                key=f"{state_prefix}_np_{idx}",
            )
            steps[idx]["expected_status"] = int(
                nc3.number_input(
                    "HTTP Status",
                    min_value=100,
                    max_value=599,
                    value=int(step.get("expected_status") or 200),
                    key=f"{state_prefix}_ns_{idx}",
                )
            )
        elif new_action == "press":
            pc1, pc2 = r1c2.columns([1, 2])
            cur_k = str(step.get("value") or "Enter")
            if cur_k not in SUPPORTED_PRESS_KEYS:
                cur_k = "Enter"
            steps[idx]["value"] = pc1.selectbox(
                "Key",
                SUPPORTED_PRESS_KEYS,
                index=SUPPORTED_PRESS_KEYS.index(cur_k),
                key=f"{state_prefix}_pk_{idx}",
            )
            loc = step.get("locator") or {}
            pc2.caption("Optional target element; leave blank to press on focused element.")
            if loc:
                pc2.caption(f"Target: `{loc.get('by')}:{loc.get('value')}`")

        if new_action in LOCATOR_ACTIONS:
            loc = dict(step.get("locator") or {"by": "label", "value": "", "exact": False})
            if elem_display_map:
                pick = st.selectbox(
                    "Quick-pick from discovered elements",
                    ["(keep manual locator)", *elem_display_map.keys()],
                    key=f"{state_prefix}_pick_{idx}",
                )
                if pick != "(keep manual locator)":
                    loc = deepcopy(elem_display_map[pick])
                    steps[idx]["locator"] = loc
            lc1, lc2, lc3, lc4 = st.columns([1, 1, 3, 1])
            cur_by = str(loc.get("by") or "label")
            if cur_by not in SUPPORTED_LOCATOR_STRATEGIES:
                cur_by = "label"
            loc["by"] = lc1.selectbox(
                "Locator By",
                SUPPORTED_LOCATOR_STRATEGIES,
                index=SUPPORTED_LOCATOR_STRATEGIES.index(cur_by),
                key=f"{state_prefix}_lby_{idx}",
            )
            if loc["by"] == "role":
                loc["role"] = lc2.text_input(
                    "Role",
                    value=str(loc.get("role") or "button"),
                    key=f"{state_prefix}_lrole_{idx}",
                )
            else:
                lc2.write("")
            loc["value"] = lc3.text_input(
                "Locator Value",
                value=str(loc.get("value") or ""),
                key=f"{state_prefix}_lval_{idx}",
            )
            loc["exact"] = lc4.checkbox(
                "Exact", value=bool(loc.get("exact", False)), key=f"{state_prefix}_lex_{idx}"
            )
            steps[idx]["locator"] = loc

            if new_action in {"fill", "select"}:
                vc1, vc2 = st.columns([3, 2])
                steps[idx]["value"] = vc1.text_input(
                    "Test Data / Value (supports {{vars.NAME}})",
                    value=str(step.get("value") or ""),
                    key=f"{state_prefix}_val_{idx}",
                )
                if new_action == "fill":
                    steps[idx]["secret_ref"] = vc2.text_input(
                        "OR Secret Ref (runtime only, e.g. APP_PASSWORD)",
                        value=str(step.get("secret_ref") or ""),
                        key=f"{state_prefix}_sec_{idx}",
                    )
            elif new_action in {"assert_text", "assert_not_text", "assert_value"}:
                steps[idx]["expected"] = st.text_input(
                    "Expected text / value (supports {{vars.NAME}})",
                    value=str(step.get("expected") or ""),
                    key=f"{state_prefix}_exp_{idx}",
                )
            elif new_action == "assert_count":
                steps[idx]["expected_count"] = int(
                    st.number_input(
                        "Expected Count",
                        min_value=0,
                        max_value=1000,
                        value=int(step.get("expected_count") or 0),
                        key=f"{state_prefix}_cnt_{idx}",
                    )
                )
            elif new_action == "extract_text":
                ec1, ec2 = st.columns([2, 3])
                steps[idx]["var_name"] = ec1.text_input(
                    "Variable Name (non-sensitive, e.g. order_ref)",
                    value=str(step.get("var_name") or ""),
                    key=f"{state_prefix}_var_{idx}",
                )
                steps[idx]["regex"] = ec2.text_input(
                    "Optional Regex (group 1 captured)",
                    value=str(step.get("regex") or ""),
                    key=f"{state_prefix}_rx_{idx}",
                )

st.session_state[steps_key] = steps

add_c1, add_c2, val_c, save_c, clr_c = st.columns([2, 1, 1, 2, 1])
add_action_choice = add_c1.selectbox(
    "Add Step Action",
    SUPPORTED_WEB_ACTIONS,
    format_func=lambda a: f"{ACTION_LABELS.get(a, a)}",
    key=f"{state_prefix}_add_choice",
    label_visibility="collapsed",
)
if add_c2.button("+ Add Step", key=f"{state_prefix}_add_btn"):
    st.session_state[steps_key] = step_add(steps, add_action_choice)
    st.rerun()

built_plan = build_plan_from_steps(name=wf_title, steps=steps)

if val_c.button("Validate Plan", key=f"{state_prefix}_val_btn"):
    ok, errs, _ = validate_plan_dict(built_plan)
    if ok:
        st.success(f"Valid ActionPlan ({len(built_plan['steps'])} step(s)).")
    else:
        for err in errs:
            st.error(err)

save_label = "Save New Revision" if editing_meta else "Save Workflow"
if save_c.button(save_label, type="primary", key=f"{state_prefix}_save_btn"):
    ok, errs, _ = validate_plan_dict(built_plan)
    if not ok:
        for err in errs:
            st.error(err)
    else:
        try:
            payload: dict[str, Any] = {
                "title": wf_title.strip() or "Untitled workflow",
                "plan": built_plan,
                "requirement_id": req_options[chosen_req_lbl],
                "case_id": case_options[chosen_case_lbl],
                "unresolved_questions": list(st.session_state.get(questions_key) or []),
            }
            if editing_meta:
                payload["expected_version"] = editing_meta["version"]
                saved = client.patch(
                    f"/projects/{pid}/workflows/{editing_meta['id']}",
                    json_body=payload,
                ).get("data", {})
                st.success(f"Saved {saved['display_id']} (rev {saved['revision_no']}).")
            else:
                saved = client.post(
                    f"/projects/{pid}/workflows",
                    json_body=payload,
                ).get("data", {})
                st.success(f"Created {saved['display_id']} (rev {saved['revision_no']}).")
            st.session_state.pop(editing_wf_key, None)
            st.rerun()
        except ApiClientError as exc:
            st.error(exc.message)

if clr_c.button("Reset", key=f"{state_prefix}_reset_btn"):
    st.session_state[steps_key] = [default_step("navigate")]
    st.session_state[title_key] = "New functional workflow"
    st.session_state[questions_key] = []
    st.session_state.pop(editing_wf_key, None)
    st.rerun()

# ---- Advanced Raw JSON Mode (same ActionPlan contract!) ----
with st.expander("Advanced: Raw JSON Mode", expanded=False):
    st.caption(
        "Both the Visual Builder and Raw JSON editor validate against the exact same ActionPlan schema."
    )
    with st.form(f"{state_prefix}_raw_json_form"):
        raw_title = st.text_input("Workflow Title (JSON)", value=wf_title or "View order details")
        raw_json = st.text_area(
            "Typed Action Plan JSON",
            value=json.dumps(built_plan if steps else SAMPLE_PLAN, indent=2),
            height=220,
        )
        if st.form_submit_button("Save from Raw JSON"):
            try:
                parsed = json.loads(raw_json)
                created = client.post(
                    f"/projects/{pid}/workflows",
                    json_body={
                        "title": raw_title,
                        "plan": parsed,
                        "requirement_id": req_options[chosen_req_lbl],
                        "case_id": case_options[chosen_case_lbl],
                    },
                ).get("data", {})
                st.success(
                    f"Saved workflow {created['display_id']} (rev {created['revision_no']})."
                )
                st.rerun()
            except (ValueError, ApiClientError) as exc:
                st.error(getattr(exc, "message", str(exc)))

# ---- Saved Workflows & Traceability ----
st.divider()
st.subheader("Saved Workflows & Traceability")
if not workflows:
    st.caption("No workflows saved yet.")

for wf in workflows:
    trace_bits = []
    if wf.get("requirement_display_id"):
        trace_bits.append(f"REQ: {wf['requirement_display_id']}")
    if wf.get("case_display_id"):
        trace_bits.append(f"TC: {wf['case_display_id']}")
    trace_bits.append(f"Runs: {wf.get('run_count', 0)}")
    trace_bits.append(f"Findings: {wf.get('finding_count', 0)}")
    trace_str = " | ".join(trace_bits)
    with st.expander(
        f"{wf['display_id']} (rev {wf['revision_no']}) — {wf['title']}   [{trace_str}]"
    ):
        for i, s in enumerate(wf["steps"], start=1):
            st.text(step_summary_label(s, i))
        if wf.get("unresolved_questions"):
            st.warning("Unresolved questions: " + "; ".join(wf["unresolved_questions"]))
        if st.button("Open in Visual Builder", key=f"wf_edit_{wf['id']}"):
            st.session_state[title_key] = wf["title"]
            st.session_state[steps_key] = deepcopy(wf["steps"])
            st.session_state[questions_key] = list(wf.get("unresolved_questions") or [])
            st.session_state[editing_wf_key] = {
                "id": wf["id"],
                "display_id": wf["display_id"],
                "version": wf["version"],
                "revision_no": wf["revision_no"],
            }
            st.rerun()
        if env_map:
            chosen_env = st.selectbox(
                "Target Environment", list(env_map.keys()), key=f"wf_env_{wf['id']}"
            )
            allow_mut = st.checkbox(
                "Allow mutating actions (fill/select/check/clear/press)",
                value=bool(wf.get("allow_mutations")),
                key=f"wf_mut_{wf['id']}",
            )
            wf_reuse = st.checkbox(
                "Reuse saved staging login state (in-memory only, non-production)",
                value=False,
                key=f"wf_reuse_{wf['id']}",
            )
            c1, c2, c3 = st.columns(3)
            if c1.button("Approve Plan", key=f"wf_app_{wf['id']}"):
                try:
                    app_rec = client.post(
                        f"/projects/{pid}/workflows/{wf['id']}/approve",
                        json_body={
                            "environment_id": env_map[chosen_env],
                            "allow_mutations": allow_mut,
                        },
                    ).get("data", {})
                    st.session_state[f"approval_{wf['id']}"] = app_rec["approval_id"]
                    st.success(
                        f"Approved hash `{app_rec['plan_hash'][:12]}...` (expires {app_rec['expires_at'][:19]}Z)"
                    )
                except ApiClientError as exc:
                    st.error(exc.message)
            app_id = st.session_state.get(f"approval_{wf['id']}")
            if app_id and c2.button("Run Approved Replay", key=f"wf_run_{wf['id']}"):
                try:
                    run_out = client.post(
                        f"/projects/{pid}/workflows/{wf['id']}/run",
                        json_body={
                            "approval_id": app_id,
                            "headless": True,
                            "reuse_auth_state": wf_reuse,
                        },
                        timeout=120.0,
                    ).get("data", {})
                    st.session_state.pop(f"approval_{wf['id']}", None)
                    st.info(
                        f"Run `{run_out['run_id'][:8]}` outcome: **{run_out['outcome'].upper()}** — {run_out['summary']}"
                    )
                    st.rerun()
                except ApiClientError as exc:
                    st.error(exc.message)
            if c3.button("Export Python (Review-Only)", key=f"wf_exp_{wf['id']}"):
                try:
                    py_code = client.download(
                        f"/projects/{pid}/workflows/{wf['id']}/export-python"
                    ).decode("utf-8")
                    st.code(py_code, language="python")
                except ApiClientError as exc:
                    st.error(exc.message)

st.divider()
st.subheader("Recent Workflow Runs")
for r in runs[:15]:
    with st.expander(
        f"[{r['outcome'].upper()}] {r['id'][:8]} — {r['summary']} ({r['created_at'][:19]}Z)"
    ):
        st.dataframe(r["steps"], use_container_width=True)
        for s in r["steps"]:
            if s.get("screenshot_key"):
                try:
                    blob = client.download(f"/projects/{pid}/evidence/{s['screenshot_key']}")
                    st.image(
                        blob, caption=f"Step {s['step_index']} failure/blocked evidence", width=640
                    )
                except ApiClientError:
                    pass
