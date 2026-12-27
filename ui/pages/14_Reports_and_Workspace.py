"""Personal QA Workspace, Unified Findings, Metrics, Reports & Backup (SRS v2.0 P5-01..P5-10)."""

from __future__ import annotations

from datetime import date

import streamlit as st
from ui.api_client import ApiClientError, get_client, render_sidebar_project_selector

st.set_page_config(page_title="Reports & Workspace — TestPilot AI", layout="wide")
client = get_client()
active_project = render_sidebar_project_selector(client)
st.title("Reports, Metrics & QA Workspace (Deterministic — No AI Required)")

try:
    cap = client.get("/reporting/capability").get("data", {})
except ApiClientError as exc:
    st.error(exc.message)
    st.stop()

if not cap.get("enabled"):
    st.warning(
        "Phase 5 QA Workspace & Reporting is disabled. Set `ENABLE_REPORTING=true` in `.env` "
        "and restart the API to enable."
    )
    st.stop()

if active_project is None:
    st.info("Create or select a project first in Project Settings.")
    st.stop()

pid = active_project["id"]
tab_dash, tab_inbox, tab_runs, tab_rep, tab_bak = st.tabs(
    ["Dashboard Metrics", "Unified Findings → Bug", "Runs & Retest", "Daily / Weekly Report", "Backup & Verify"]
)

with tab_dash:
    try:
        m = client.get(f"/projects/{pid}/metrics/dashboard").get("data", {})
    except ApiClientError as exc:
        st.error(exc.message)
        m = {}
    if m:
        ex = m.get("execution", {})
        cov = m.get("coverage", {})
        fnd = m.get("findings", {})
        bugs = m.get("bugs", {})
        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("Pass Rate (Asserted)", ex.get("pass_rate_display", "N/A"))
        c2.metric("Run Completion", ex.get("completion_display", "N/A"))
        c3.metric("Design Coverage", cov.get("design_display", "N/A"))
        c4.metric("Execution Coverage", cov.get("execution_display", "N/A"))
        c5.metric("Heuristic Findings", fnd.get("total", 0))
        st.caption(
            "Heuristic findings (text/layout/visual candidates) are strictly separated from asserted "
            "PASS/FAIL outcomes and requirement coverage."
        )
        col_a, col_b = st.columns(2)
        with col_a:
            st.markdown("**Findings by Review Status**")
            st.json(fnd.get("by_status", {}))
        with col_b:
            st.markdown("**Distinct Bugs by Severity / Status**")
            st.json({"by_status": bugs.get("by_status", {}), "by_severity": bugs.get("by_severity", {})})

with tab_inbox:
    st.subheader("Unified Findings Inbox (Browser · UI/Text · Field · API)")
    status_f = st.selectbox(
        "Filter Status", options=["ALL", "NEW", "NEEDS_REVIEW", "CONFIRMED", "REJECTED", "NEEDS_CLARIFICATION"]
    )
    params = {} if status_f == "ALL" else {"status_filter": status_f}
    try:
        items = client.get(f"/projects/{pid}/findings/inbox", params=params).get("data", [])
    except ApiClientError as exc:
        st.error(exc.message)
        items = []

    if not items:
        st.info("No findings match the active filter.")
    for item in items[:40]:
        with st.expander(f"[{item['status']}] {item['display_id']} · {item['source']} · {item['title']}"):
            st.write(f"**Rule**: `{item['rule_id']}` · **Route**: `{item['route']}` · **Viewport**: `{item['viewport']}`")
            st.write(f"**Actual**: {item['actual']}")
            st.write(f"**Expected**: {item['expected'] or 'Needs clarification — no approved expectation recorded.'}")
            if st.button("Convert to Draft Bug", key=f"conv_bug_{item['id']}"):
                try:
                    bug = client.post(f"/projects/{pid}/findings/{item['id']}/bug-draft", json_body={}).get("data", {})
                    st.success(f"Created Draft Bug `{bug['display_id']}` (no unverified root cause added).")
                except ApiClientError as exc:
                    st.error(exc.message)

with tab_runs:
    st.subheader("Test Runs & Retest Explorer")
    try:
        runs = client.get(f"/projects/{pid}/runs").get("data", [])
    except ApiClientError as exc:
        st.error(exc.message)
        runs = []
    if not runs:
        st.info("No manual/mixed test runs created yet.")
    for r in runs:
        rm = r.get("metrics", {})
        with st.expander(f"[{r['state'].upper()}] {r['name']} — Pass Rate: {rm.get('pass_rate_display')} · Completion: {rm.get('completion_display')}"):
            st.dataframe(r.get("cases", []), use_container_width=True)

with tab_rep:
    st.subheader("Daily / Weekly QA Report")
    with st.form("qa_report_form"):
        c1, c2, c3 = st.columns(3)
        sd = c1.date_input("Start Date", value=date.today())
        ed = c2.date_input("End Date", value=date.today())
        tz = c3.text_input("IANA Timezone", value="Asia/Kolkata")
        notes = st.text_area("Tester Work Notes (optional)", placeholder="Reviewed login & checkout flows")
        if st.form_submit_button("Generate Report"):
            try:
                rep = client.post(
                    f"/projects/{pid}/reports/summary",
                    json_body={
                        "start_date": sd.isoformat(),
                        "end_date": ed.isoformat(),
                        "timezone": tz.strip() or "Asia/Kolkata",
                        "tester_notes": notes,
                    },
                ).get("data", {})
                st.session_state["last_p5_report"] = rep
                st.session_state["last_p5_report_params"] = {
                    "start_date": sd.isoformat(),
                    "end_date": ed.isoformat(),
                    "timezone": tz.strip() or "Asia/Kolkata",
                    "tester_notes": notes,
                }
            except ApiClientError as exc:
                st.error(exc.message)

    if st.session_state.get("last_p5_report"):
        rep = st.session_state["last_p5_report"]
        st.markdown(rep.get("markdown", ""))
        st.code(rep.get("markdown", ""), language="markdown")

with tab_bak:
    st.subheader("Online SQLite Backup & Integrity Check")
    if st.button("Create Verified Backup Archive"):
        try:
            bak = client.post("/backups/create").get("data", {})
            st.success(f"Backup created: `{bak['backup_path']}` ({bak['file_count']} files).")
        except ApiClientError as exc:
            st.error(exc.message)
