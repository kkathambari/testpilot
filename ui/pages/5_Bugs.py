"""Bug drafting, review, lifecycle, and export page (FR-106, FR-107)."""

from __future__ import annotations

import streamlit as st
from ui.api_client import ApiClientError, get_client, render_sidebar_project_selector, status_badge
from ui.bugs_helpers import resolve_bugs_ui_state

st.set_page_config(page_title="Bugs — TestPilot AI", layout="wide")
client = get_client()
active_project = render_sidebar_project_selector(client)
st.title("Bug Reports")

if active_project is None:
    st.info("Create or select a project first in Project Settings.")
    st.stop()

pid = active_project["id"]
try:
    cases = client.get(f"/projects/{pid}/cases", params={"limit": 100}).get("data", [])
except ApiClientError:
    cases = []
case_opts = {"(None)": None, **{f"{c['display_id']} — {c['title']}": c["id"] for c in cases}}

try:
    health = client.get("/health").get("data", {})
    ollama_info = health.get("ollama", {})
except ApiClientError:
    ollama_info = {"provider": "unavailable", "reachable": False, "model_installed": False}

ai_state, tab_labels, ai_banner = resolve_bugs_ui_state(ollama_info)
if ai_state == "enabled":
    st.info(ai_banner)
elif ai_state == "disabled":
    st.caption(ai_banner)
else:
    st.warning(ai_banner)

tab_objs = st.tabs(tab_labels)
tabs_by_name = dict(zip(tab_labels, tab_objs, strict=True))
tab_ai = tabs_by_name["AI-Assisted Draft"]
tab_manual = tabs_by_name["Manual Bug Entry"]
tab_list = tabs_by_name["Saved Bugs & Export"]

with tab_ai:
    st.caption(
        "Missing actual behavior stays marked Unknown. Root cause is never asserted without evidence."
    )
    if ai_state != "enabled":
        st.warning(
            "AI-Assisted drafting is currently disabled or unavailable. "
            "Use the **Manual Bug Entry** tab to record defects directly."
        )
    with st.form("ai_bug_form"):
        notes = st.text_area("Tester Observation Notes", height=130, disabled=ai_state != "enabled")
        c1, c2 = st.columns(2)
        expected = c1.text_area("Expected Behavior", height=80, disabled=ai_state != "enabled")
        actual = c2.text_area(
            "Actual Behavior (leave blank if unknown)", height=80, disabled=ai_state != "enabled"
        )
        e1, e2, e3 = st.columns(3)
        env_label = e1.text_input("Environment", placeholder="QA", disabled=ai_state != "enabled")
        build_label = e2.text_input("Build", placeholder="v1.0.0", disabled=ai_state != "enabled")
        case_pick = e3.selectbox(
            "Related Test Case", list(case_opts.keys()), disabled=ai_state != "enabled"
        )
        if st.form_submit_button("Draft Bug with AI", disabled=ai_state != "enabled"):
            try:
                job = client.post(
                    f"/projects/{pid}/ai/bug-draft",
                    json_body={
                        "notes": notes,
                        "expected": expected,
                        "actual": actual,
                        "environment_label": env_label,
                        "build_label": build_label,
                        "case_id": case_opts[case_pick],
                    },
                ).get("data", {})
                st.session_state["last_bug_job"] = job["job_id"]
                st.info(f"Bug draft job queued: `{job['job_id']}`")
            except ApiClientError as exc:
                st.error(exc.message)

    bug_job_id = st.session_state.get("last_bug_job")
    if bug_job_id:
        try:
            job = client.get(f"/jobs/{bug_job_id}").get("data", {})
            st.write(
                f"Job `{bug_job_id}`: {status_badge(job['state'])} — {job.get('progress_message', '')}"
            )
            if st.button("Refresh Bug Job"):
                st.rerun()
            if job["state"] == "failed":
                st.error(job.get("error_message") or "Bug draft failed.")
            elif job["state"] == "succeeded":
                out = job.get("output", {})
                st.success(
                    f"Draft created: **{out.get('display_id')}**. Review it in 'Saved Bugs & Export'."
                )
                if out.get("missing_fields"):
                    st.warning("Missing fields flagged: " + ", ".join(out["missing_fields"]))
        except ApiClientError as exc:
            st.error(exc.message)

with tab_manual:
    with st.form("manual_bug_form"):
        b_title = st.text_input("Bug Title")
        b_desc = st.text_area("Description", height=80)
        b_pre = st.text_input("Preconditions")
        b_steps = st.text_area("Steps to Reproduce (one per line)", height=100)
        c1, c2 = st.columns(2)
        b_exp = c1.text_area("Expected", height=70)
        b_act = c2.text_area("Actual (leave blank to mark Unknown)", height=70)
        s1, s2, s3 = st.columns(3)
        b_sev = s1.selectbox("Severity (impact)", ["Critical", "High", "Medium", "Low"], index=2)
        b_pri = s2.selectbox("Priority (urgency)", ["P0", "P1", "P2", "P3"], index=2)
        b_rep = s3.selectbox("Reproducibility", ["Always", "Sometimes", "Rare", "Unknown"], index=3)
        b_sev_r = st.text_input("Severity Rationale")
        b_pri_r = st.text_input("Priority Rationale")
        m1, m2, m3 = st.columns(3)
        b_env = m1.text_input("Env Label", placeholder="QA")
        b_build = m2.text_input("Build Label", placeholder="v1.0.0")
        b_case = m3.selectbox("Linked Case", list(case_opts.keys()))
        if st.form_submit_button("Save Bug Draft"):
            try:
                created = client.post(
                    f"/projects/{pid}/bugs",
                    json_body={
                        "title": b_title,
                        "description": b_desc,
                        "preconditions": b_pre,
                        "steps": [s.strip() for s in b_steps.splitlines() if s.strip()],
                        "expected": b_exp,
                        "actual": b_act,
                        "environment_label": b_env,
                        "build_label": b_build,
                        "severity": b_sev,
                        "severity_rationale": b_sev_r,
                        "priority": b_pri,
                        "priority_rationale": b_pri_r,
                        "reproducibility": b_rep,
                        "related_case_id": case_opts[b_case],
                    },
                ).get("data", {})
                st.success(f"Saved {created['display_id']}.")
                st.rerun()
            except ApiClientError as exc:
                st.error(exc.message)

with tab_list:
    try:
        bugs = client.get(f"/projects/{pid}/bugs", params={"limit": 100}).get("data", [])
    except ApiClientError as exc:
        st.error(exc.message)
        bugs = []
    if not bugs:
        st.caption("No bugs recorded yet.")
    for b in bugs:
        with st.expander(
            f"{status_badge(b['status'])} {b['display_id']} — {b['title']} · {b['severity']} / {b['priority']}"
        ):
            if b.get("missing_fields"):
                st.warning("Missing fields: " + ", ".join(b["missing_fields"]))
            st.write(f"**Expected:** {b['expected']}")
            st.write(f"**Actual:** {b['actual']}")
            if b.get("steps"):
                st.write(
                    "**Steps:**\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(b["steps"], 1))
                )
            st.caption(
                f"Severity rationale: {b.get('severity_rationale') or '—'} | "
                f"Priority rationale: {b.get('priority_rationale') or '—'}"
            )
            if b.get("suspected_cause"):
                st.info(b["suspected_cause"])
            t1, t2 = st.columns([1, 2])
            if b["status"] == "Draft" and t1.button("Promote to Open", key=f"open_{b['id']}"):
                try:
                    client.post(
                        f"/projects/{pid}/bugs/{b['id']}/transition",
                        json_body={
                            "expected_version": b["version"],
                            "to_status": "Open",
                            "note": "Reviewed by tester",
                        },
                    )
                    st.rerun()
                except ApiClientError as exc:
                    st.error(exc.message)

    st.divider()
    ec1, ec2, ec3 = st.columns(3)
    b_scope = ec1.selectbox("Bug Export Scope", ["all", "reviewed", "draft"])
    b_fmt = ec2.selectbox("Bug Export Format", ["xlsx", "csv"])
    if ec3.button("Prepare Bug Export"):
        try:
            rec = client.post(
                f"/projects/{pid}/exports",
                json_body={"export_type": "bugs", "format": b_fmt, "scope": b_scope},
            ).get("data", {})
            blob = client.download(f"/projects/{pid}/exports/{rec['id']}/content")
            st.session_state["last_bug_export"] = {
                "filename": rec["filename"],
                "bytes": blob,
                "row_count": rec["row_count"],
                "mime": (
                    "text/csv"
                    if b_fmt == "csv"
                    else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                ),
            }
        except ApiClientError as exc:
            st.error(exc.message)
    exp_ready = st.session_state.get("last_bug_export")
    if exp_ready:
        st.download_button(
            f"Download {exp_ready['filename']} ({exp_ready['row_count']} bug(s))",
            data=exp_ready["bytes"],
            file_name=exp_ready["filename"],
            mime=exp_ready["mime"],
        )
