"""Supervised Intelligent Testing Agent Workspace (SRS v2.0 P6-01..P6-10)."""

from __future__ import annotations

import streamlit as st
from ui.api_client import ApiClientError, get_client, render_sidebar_project_selector

st.set_page_config(page_title="Agent Workspace — TestPilot AI", layout="wide")
client = get_client()
active_project = render_sidebar_project_selector(client)
st.title("Supervised Testing Agent (Human-Approved Bounded Plans)")
st.caption(
    "Connects deterministic Phase 2–5 tools behind explicit canonical plan-hash approvals, "
    "finite allowlisted tools (max 10 steps), and full append-only audit trails. "
    "Works completely offline even when Ollama is unavailable."
)

try:
    cap = client.get("/agent/capability").get("data", {})
except ApiClientError as exc:
    st.error(exc.message)
    st.stop()

if not cap.get("enabled"):
    st.warning(
        "Phase 6 Supervised Testing Agent is disabled. Set `ENABLE_AGENT=true` in `.env` "
        "and restart the API to enable."
    )
    st.stop()

if active_project is None:
    st.info("Create or select a project first in Project Settings.")
    st.stop()

pid = active_project["id"]
try:
    envs = client.get(f"/projects/{pid}/environments").get("data", [])
except ApiClientError as exc:
    st.error(exc.message)
    envs = []

tab_plan, tab_tasks, tab_reg = st.tabs(
    ["Propose & Approve Plan", "Tasks & Audit Trail", "Regression Recommendations"]
)

with tab_plan:
    with st.form("agent_task_form"):
        prompt_text = st.text_area(
            "Testing Request",
            value="Inspect UI labels on the page, check the sample order API, recommend regressions, and draft a daily report.",
        )
        env_options = {"(None — ask for scope)": None}
        for e in envs:
            env_options[f"{e['name']} ({e['kind']} · {e['base_url']})"] = e["id"]
        env_label = st.selectbox("Authorized Environment", options=list(env_options.keys()))
        target_url = st.text_input("Approved Page URL (for UI/text scan, optional)", value="")
        api_path = st.text_input(
            "Approved Relative API Path (optional)", value="/api/orders/sample"
        )
        if st.form_submit_button("Propose Bounded Plan (No Execution)"):
            try:
                task = client.post(
                    f"/projects/{pid}/agent/tasks",
                    json_body={
                        "prompt_text": prompt_text.strip(),
                        "environment_id": env_options[env_label],
                        "target_url": target_url.strip() or None,
                        "api_path": api_path.strip() or None,
                    },
                ).get("data", {})
                st.session_state["active_agent_task"] = task
                st.success(f"Created `{task['display_id']}` — State: **{task['state']}**")
                st.rerun()
            except ApiClientError as exc:
                st.error(exc.message)

with tab_tasks:
    try:
        tasks = client.get(f"/projects/{pid}/agent/tasks").get("data", [])
    except ApiClientError as exc:
        st.error(exc.message)
        tasks = []

    if not tasks:
        st.info("No agent tasks proposed yet.")
    for t in tasks:
        with st.expander(f"[{t['state']}] {t['display_id']} — {t['prompt_text'][:80]}"):
            st.caption(f"Plan Hash: `{t.get('plan_hash') or '(none)'}`")
            if t.get("unresolved_questions"):
                st.warning("Unresolved questions before execution:")
                for q in t["unresolved_questions"]:
                    st.write(f"- {q}")
            if t.get("plan"):
                st.markdown("**Proposed Tool Steps (Allowlisted)**")
                st.dataframe(t["plan"], use_container_width=True)
            c1, c2, c3 = st.columns(3)
            if t["state"] == "Validated" and c1.button(
                "Approve Exact Plan Hash", key=f"app_{t['id']}"
            ):
                try:
                    client.post(
                        f"/projects/{pid}/agent/tasks/{t['id']}/approve",
                        json_body={"expected_plan_hash": t["plan_hash"]},
                    )
                    st.rerun()
                except ApiClientError as exc:
                    st.error(exc.message)
            if t["state"] == "Approved" and c1.button(
                "Execute Approved Plan", key=f"exe_{t['id']}"
            ):
                try:
                    client.post(f"/projects/{pid}/agent/tasks/{t['id']}/execute", timeout=120.0)
                    st.rerun()
                except ApiClientError as exc:
                    st.error(exc.message)
            if t["state"] not in {"Completed", "Canceled"} and c2.button(
                "Cancel Task", key=f"can_{t['id']}"
            ):
                try:
                    client.post(f"/projects/{pid}/agent/tasks/{t['id']}/cancel")
                    st.rerun()
                except ApiClientError as exc:
                    st.error(exc.message)
            if t.get("summary"):
                st.markdown("**Evidence-Grounded Summary**")
                st.json(t["summary"])
            if t.get("execution_log"):
                st.markdown("**Execution Log**")
                st.dataframe(t["execution_log"], use_container_width=True)
            try:
                audit = client.get(f"/projects/{pid}/agent/tasks/{t['id']}/audit").get("data", [])
                if audit:
                    st.markdown("**Append-Only Audit Trail**")
                    st.dataframe(audit, use_container_width=True)
            except ApiClientError:
                pass

with tab_reg:
    st.subheader("Advisory Regression Recommendations (Never Auto-Run)")
    try:
        recs = client.get(f"/projects/{pid}/regression/recommendations").get("data", {})
        st.caption(recs.get("note", ""))
        if recs.get("recommendations"):
            st.dataframe(recs["recommendations"], use_container_width=True)
        else:
            st.info("No open findings or saved cases yet.")
    except ApiClientError as exc:
        st.error(exc.message)
