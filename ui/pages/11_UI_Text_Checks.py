"""UI, Text, Responsive Layout & Visual Baseline Checks (SRS v2.0 P3-01..P3-05, P3-09..P3-10)."""

from __future__ import annotations

import json

import streamlit as st
from ui.api_client import ApiClientError, get_client, render_sidebar_project_selector

st.set_page_config(page_title="UI & Text Checks — TestPilot AI", layout="wide")
client = get_client()
active_project = render_sidebar_project_selector(client)
st.title("UI, Text & Visual Checks (Deterministic — No AI Required)")

try:
    cap = client.get("/inspections/capability").get("data", {})
except ApiClientError as exc:
    st.error(exc.message)
    st.stop()

if not cap.get("enabled"):
    st.warning(
        "Phase 3 UI, Text & Input Validation checks are disabled. Set `ENABLE_UI_CHECKS=true` "
        "in `.env` and restart the API to enable."
    )
    st.caption(f"Playwright status: {cap.get('message', '')}")
    st.stop()

if active_project is None:
    st.info("Create or select a project first in Project Settings.")
    st.stop()

pid = active_project["id"]
try:
    envs = client.get(f"/projects/{pid}/environments").get("data", [])
except ApiClientError as exc:
    st.error(exc.message)
    st.stop()

tab_scan, tab_visual, tab_exc = st.tabs(
    ["Quick & Responsive Scan", "Visual Baselines & Diff", "Rule Exceptions & Allowlist"]
)

with tab_scan:
    if not envs:
        st.warning("Configure an authorized non-production environment in Project Settings first.")
    else:
        with st.form("p3_ui_scan_form"):
            env_map = {f"{e['name']} ({e['kind']} · {e['base_url']})": e for e in envs}
            picked_label = st.selectbox("Authorized Environment", options=list(env_map.keys()))
            picked_env = env_map[picked_label]
            scan_url = st.text_input(
                "Approved Page URL",
                value=f"{picked_env['base_url'].rstrip('/')}/ui-showcase?mode=flawed",
            )
            vp_choices = st.multiselect(
                "Viewports",
                options=["1440x900", "768x1024", "390x844"],
                default=["1440x900", "390x844"],
            )
            allowlist_raw = st.text_input(
                "Extra Allowlisted Terms (comma-separated)",
                placeholder="Order Details@@, SampleBrand™",
            )
            preferred_raw = st.text_input(
                "Preferred Terminology JSON (optional)",
                placeholder='{"signin": "Sign in"}',
            )
            scan_reuse_auth = st.checkbox(
                "Reuse saved staging login state (in-memory only, non-production)",
                value=False,
            )
            if st.form_submit_button("Run Deterministic Scan"):
                vp_list = []
                for v in vp_choices:
                    parts = v.split("x")
                    if len(parts) == 2:
                        vp_list.append([int(parts[0]), int(parts[1])])
                allow_terms = [t.strip() for t in allowlist_raw.split(",") if t.strip()]
                pref_dict: dict[str, str] = {}
                if preferred_raw.strip():
                    try:
                        parsed = json.loads(preferred_raw)
                        if isinstance(parsed, dict):
                            pref_dict = {str(k): str(val) for k, val in parsed.items()}
                    except json.JSONDecodeError:
                        st.error("Preferred terminology must be valid JSON object.")
                        st.stop()
                try:
                    res = client.post(
                        f"/projects/{pid}/inspections/scan",
                        json_body={
                            "environment_id": picked_env["id"],
                            "url": scan_url.strip(),
                            "viewports": vp_list or [[1440, 900]],
                            "allowlisted_terms": allow_terms,
                            "preferred_terms": pref_dict,
                            "reuse_auth_state": scan_reuse_auth,
                        },
                        timeout=90.0,
                    ).get("data", {})
                    st.session_state["last_p3_scan"] = res
                    st.success(
                        f"Scan complete: {res.get('total_findings_created', 0)} new candidate finding(s), "
                        f"{res.get('total_findings_deduplicated', 0)} deduplicated."
                    )
                except ApiClientError as exc:
                    st.error(exc.message)

    scan_data = st.session_state.get("last_p3_scan")
    if scan_data:
        for s in scan_data.get("scans", []):
            with st.expander(f"Viewport {s['viewport']} — {s['route']}", expanded=True):
                c1, c2, c3, c4 = st.columns(4)
                c1.metric("Text Candidates", len(s.get("text_findings", [])))
                c2.metric("Layout Candidates", len(s.get("layout_findings", [])))
                c3.metric("A11y Findings", len(s.get("a11y_findings", [])))
                c4.metric("Observation ID", s["observation_id"][:8])
                if s.get("text_findings"):
                    st.markdown("**Rendered Text Anomalies (Candidate — Review Required)**")
                    st.dataframe(s["text_findings"], use_container_width=True)
                if s.get("layout_findings"):
                    st.markdown("**DOM Layout / Responsive Candidates**")
                    st.dataframe(s["layout_findings"], use_container_width=True)
                if s.get("a11y_findings"):
                    st.markdown("**Accessibility Structural Checks**")
                    st.dataframe(s["a11y_findings"], use_container_width=True)
                if s.get("a11y_disclaimer"):
                    st.caption(s["a11y_disclaimer"])
                if s.get("screenshot_key"):
                    try:
                        img = client.download(f"/projects/{pid}/evidence/{s['screenshot_key']}")
                        st.image(
                            img, caption=f"{s['route']} ({s['viewport']})", use_container_width=True
                        )
                    except ApiClientError:
                        st.caption("Screenshot preview unavailable.")

with tab_visual:
    st.subheader("Approve Baseline & Compare Screenshots")
    try:
        obs_rows = client.get(f"/projects/{pid}/observations").get("data", [])
        baselines = client.get(f"/projects/{pid}/visual/baselines").get("data", [])
    except ApiClientError as exc:
        st.error(exc.message)
        obs_rows, baselines = [], []

    shot_obs = [o for o in obs_rows if o.get("screenshot_key")]
    if shot_obs:
        with st.form("approve_baseline_form"):
            obs_map = {
                f"{o['id'][:8]} · {o['viewport']} · {o['route']} ({o['source']})": o["id"]
                for o in shot_obs
            }
            chosen_obs = st.selectbox(
                "Observation Screenshot to Approve", options=list(obs_map.keys())
            )
            build_lbl = st.text_input("Build Label", value="baseline")
            tol = st.number_input(
                "Tolerance (% changed pixels)", min_value=0.0, max_value=100.0, value=0.5
            )
            masks_raw = st.text_input(
                "Dynamic Region Masks JSON (optional)",
                placeholder="[[0, 0, 200, 40]]",
            )
            if st.form_submit_button("Approve as Visual Baseline"):
                mask_list: list[list[int]] = []
                if masks_raw.strip():
                    try:
                        parsed_m = json.loads(masks_raw)
                        if isinstance(parsed_m, list):
                            mask_list = parsed_m
                    except json.JSONDecodeError:
                        st.error("Masks must be a JSON array of [x1, y1, x2, y2].")
                        st.stop()
                try:
                    client.post(
                        f"/projects/{pid}/visual/baselines",
                        json_body={
                            "observation_id": obs_map[chosen_obs],
                            "build_label": build_lbl,
                            "tolerance_percent": float(tol),
                            "masks": mask_list,
                        },
                    )
                    st.success("Baseline approved.")
                    st.rerun()
                except ApiClientError as exc:
                    st.error(exc.message)
    else:
        st.info("Run a scan or browser capture first to create screenshot observations.")

    if baselines and shot_obs:
        st.divider()
        with st.form("visual_diff_form"):
            bl_map = {
                f"{b['id'][:8]} · {b['viewport']} · {b['build_label']} · {b['route']}": b["id"]
                for b in baselines
            }
            obs_map2 = {
                f"{o['id'][:8]} · {o['viewport']} · {o['route']} ({o['source']})": o["id"]
                for o in shot_obs
            }
            sel_bl = st.selectbox("Approved Baseline", options=list(bl_map.keys()))
            sel_curr = st.selectbox("Current Observation", options=list(obs_map2.keys()))
            if st.form_submit_button("Compare Screenshots"):
                try:
                    diff_res = client.post(
                        f"/projects/{pid}/visual/diffs",
                        json_body={
                            "baseline_id": bl_map[sel_bl],
                            "current_observation_id": obs_map2[sel_curr],
                        },
                    ).get("data", {})
                    st.session_state["last_visual_diff"] = diff_res
                except ApiClientError as exc:
                    st.error(exc.message)

    diff_data = st.session_state.get("last_visual_diff")
    if diff_data:
        status_label = str(diff_data.get("status", "")).upper()
        if status_label == "MATCH":
            st.success(f"[{status_label}] {diff_data.get('reason')}")
        elif status_label == "INCOMPARABLE":
            st.warning(f"[{status_label}] {diff_data.get('reason')}")
        else:
            st.error(f"[{status_label}] {diff_data.get('reason')}")
        if diff_data.get("diff_screenshot_key"):
            try:
                d_img = client.download(
                    f"/projects/{pid}/evidence/{diff_data['diff_screenshot_key']}"
                )
                st.image(
                    d_img,
                    caption="Visual Diff Highlight (red = changed pixels)",
                    use_container_width=True,
                )
            except ApiClientError:
                st.caption("Diff image unavailable.")

with tab_exc:
    st.subheader("Project Rule Exceptions & Allowlisted Terms")
    with st.form("add_exception_form"):
        rule_id = st.text_input("Rule ID (or `*` for all text rules)", value="*")
        pattern = st.text_input("Exact Text / Pattern to Suppress", placeholder="SampleShop™")
        reason = st.text_input("Reason", placeholder="Intentional brand punctuation")
        if st.form_submit_button("Add Exception"):
            try:
                client.post(
                    f"/projects/{pid}/inspections/exceptions",
                    json_body={"rule_id": rule_id, "pattern": pattern, "reason": reason},
                )
                st.success("Exception saved.")
                st.rerun()
            except ApiClientError as exc:
                st.error(exc.message)

    try:
        excs = client.get(f"/projects/{pid}/inspections/exceptions").get("data", [])
    except ApiClientError as exc:
        st.error(exc.message)
        excs = []

    if excs:
        for e in excs:
            c1, c2, c3, c4 = st.columns([2, 3, 3, 1])
            c1.write(f"`{e['rule_id']}`")
            c2.write(e["pattern"])
            c3.caption(e.get("reason", ""))
            if c4.button("Delete", key=f"del_exc_{e['id']}"):
                try:
                    client.delete(f"/projects/{pid}/inspections/exceptions/{e['id']}")
                    st.rerun()
                except ApiClientError as exc:
                    st.error(exc.message)
    else:
        st.info("No rule exceptions configured for this project.")
