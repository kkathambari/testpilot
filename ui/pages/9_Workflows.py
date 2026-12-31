"""Workflows — Typed Replay Plans, Explicit Approval, Run History & Python Export (SRS v2.0 P2-05..P2-10)."""

from __future__ import annotations

import json

import streamlit as st
from ui.api_client import ApiClientError, get_client, render_sidebar_project_selector

SAMPLE_PLAN = {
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
except ApiClientError as exc:
    st.error(exc.message)
    st.stop()

with st.expander("Create Typed Workflow"):
    with st.form("create_wf_form"):
        wf_title = st.text_input("Workflow Title", value="View order details")
        wf_json = st.text_area(
            "Typed Action Plan JSON", value=json.dumps(SAMPLE_PLAN, indent=2), height=220
        )
        if st.form_submit_button("Save Workflow"):
            try:
                parsed = json.loads(wf_json)
                created = client.post(
                    f"/projects/{pid}/workflows",
                    json_body={"title": wf_title, "plan": parsed},
                ).get("data", {})
                st.success(
                    f"Saved workflow {created['display_id']} (rev {created['revision_no']})."
                )
                st.rerun()
            except (ValueError, ApiClientError) as exc:
                st.error(getattr(exc, "message", str(exc)))

st.subheader("Saved Workflows")
if not workflows:
    st.caption("No workflows saved yet.")
env_map = {f"{e['name']} ({e['base_url']})": e["id"] for e in envs}
for wf in workflows:
    with st.expander(f"{wf['display_id']} (rev {wf['revision_no']}) — {wf['title']}"):
        st.json({"steps": wf["steps"], "allow_mutations": wf["allow_mutations"]})
        if env_map:
            chosen_env = st.selectbox(
                "Target Environment", list(env_map.keys()), key=f"wf_env_{wf['id']}"
            )
            allow_mut = st.checkbox(
                "Allow mutating actions (fill/select/check)", key=f"wf_mut_{wf['id']}"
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
