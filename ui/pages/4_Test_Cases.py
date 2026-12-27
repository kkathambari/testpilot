"""Test Cases repository: search, filter, manual create/revise, and CSV/XLSX export (FR-105, FR-107)."""

from __future__ import annotations

import streamlit as st
from ui.api_client import ApiClientError, get_client, render_sidebar_project_selector, status_badge

CASE_TYPES = [
    "positive",
    "negative",
    "equivalence",
    "boundary",
    "validation",
    "ui",
    "accessibility",
    "smoke",
    "regression",
]

st.set_page_config(page_title="Test Cases — TestPilot AI", layout="wide")
client = get_client()
active_project = render_sidebar_project_selector(client)
st.title("Test Cases")

if active_project is None:
    st.info("Create or select a project first in Project Settings.")
    st.stop()

pid = active_project["id"]

with st.expander("Create Manual Test Case"):
    try:
        reqs = client.get(f"/projects/{pid}/requirements").get("data", [])
        modules = client.get(f"/projects/{pid}/modules").get("data", [])
    except ApiClientError:
        reqs, modules = [], []
    with st.form("create_manual_case_form"):
        title = st.text_input("Title", placeholder="Valid login succeeds and opens dashboard")
        c1, c2, c3 = st.columns(3)
        ctype = c1.selectbox("Type", CASE_TYPES)
        prio = c2.selectbox("Priority", ["P0", "P1", "P2", "P3"], index=1)
        mod_opts = {"(None)": None, **{m["name"]: m["id"] for m in modules}}
        mod_pick = c3.selectbox("Module", list(mod_opts.keys()))
        req_opts = {f"{r['display_id']} — {r['title']}": r["current_revision_id"] for r in reqs}
        linked_reqs = st.multiselect("Linked Requirements", options=list(req_opts.keys()))
        preconds = st.text_area("Preconditions (one per line)")
        steps_text = st.text_area(
            "Steps (one per line: action | expected)",
            value="Open login page | Login form is visible\nEnter valid QA credentials and submit | User is redirected to dashboard",
            height=120,
        )
        expected_summary = st.text_input("Expected Summary")
        save_approved = st.checkbox("Approve immediately (manual human-authored case)", value=False)
        confirm_dup = st.checkbox("Confirm save if duplicate warning occurs", value=False)
        if st.form_submit_button("Save Test Case"):
            parsed_steps = []
            for line in steps_text.splitlines():
                if "|" in line:
                    action, expected = line.split("|", 1)
                    parsed_steps.append(
                        {"action": action.strip(), "expected": expected.strip(), "data_ref": None}
                    )
            try:
                res = client.post(
                    f"/projects/{pid}/cases",
                    json_body={
                        "title": title,
                        "case_type": ctype,
                        "priority": prio,
                        "preconditions": [p.strip() for p in preconds.splitlines() if p.strip()],
                        "steps": parsed_steps,
                        "expected_summary": expected_summary,
                        "module_id": mod_opts[mod_pick],
                        "requirement_revision_ids": [req_opts[k] for k in linked_reqs],
                        "as_draft": not save_approved,
                        "confirm_duplicate": confirm_dup,
                    },
                )
                created = res.get("data", {})
                st.success(f"Saved {created['display_id']}.")
                dups = res.get("meta", {}).get("duplicate_warnings", [])
                if dups:
                    st.warning(
                        "Similar cases exist: "
                        + ", ".join(f"{d['display_id']} ({d['similarity']})" for d in dups)
                    )
                st.rerun()
            except ApiClientError as exc:
                st.error(exc.message)

st.divider()
f1, f2, f3, f4 = st.columns([2, 1, 1, 1])
search = f1.text_input("Search ID / Title / Summary", value="")
lifecycle_f = f2.selectbox("Status", ["all", "approved", "draft", "archived"])
type_f = f3.selectbox("Type", ["all", *CASE_TYPES])
prio_f = f4.selectbox("Priority", ["all", "P0", "P1", "P2", "P3"])

params: dict[str, object] = {"limit": 100}
if search.strip():
    params["search"] = search.strip()
if lifecycle_f != "all":
    params["lifecycle"] = lifecycle_f
if type_f != "all":
    params["case_type"] = type_f
if prio_f != "all":
    params["priority"] = prio_f

try:
    resp = client.get(f"/projects/{pid}/cases", params=params)
    cases = resp.get("data", [])
    total = resp.get("meta", {}).get("total", len(cases))
except ApiClientError as exc:
    st.error(exc.message)
    cases, total = [], 0

st.caption(f"Showing {len(cases)} of {total} test case(s).")

for c in cases:
    req_label = ", ".join(c.get("requirement_ids", [])) or "Unlinked"
    with st.expander(
        f"{status_badge(c['lifecycle'])} {c['display_id']} (r{c['revision_no']}) — {c['title']} "
        f"· {c['case_type']} · {c['priority']} · {req_label}"
    ):
        st.write(f"**Expected Summary:** {c['expected_summary']}")
        st.table(
            [
                {
                    "Step": i,
                    "Action": s.get("action", ""),
                    "Data Ref": s.get("data_ref") or "",
                    "Expected": s.get("expected", ""),
                }
                for i, s in enumerate(c.get("steps", []), start=1)
            ]
        )
        if c["lifecycle"] == "draft":
            if st.button("Approve Case", key=f"tc_app_{c['id']}"):
                try:
                    client.post(
                        f"/projects/{pid}/cases/{c['id']}/approve",
                        json_body={"expected_version": c["version"], "confirm_duplicate": True},
                    )
                    st.rerun()
                except ApiClientError as exc:
                    st.error(exc.message)

st.divider()
st.subheader("Export Test Cases (UTF-8 BOM CSV / XLSX with Formula Protection)")
ec1, ec2, ec3 = st.columns(3)
exp_scope = ec1.selectbox("Scope", ["approved", "all", "draft"])
exp_fmt = ec2.selectbox("Format", ["xlsx", "csv"])
if ec3.button("Prepare Export"):
    try:
        rec = client.post(
            f"/projects/{pid}/exports",
            json_body={"export_type": "cases", "format": exp_fmt, "scope": exp_scope},
        ).get("data", {})
        blob = client.download(f"/projects/{pid}/exports/{rec['id']}/content")
        st.session_state["last_case_export"] = {
            "filename": rec["filename"],
            "bytes": blob,
            "row_count": rec["row_count"],
            "mime": (
                "text/csv"
                if exp_fmt == "csv"
                else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            ),
        }
    except ApiClientError as exc:
        st.error(exc.message)

exp_ready = st.session_state.get("last_case_export")
if exp_ready:
    st.success(f"Export ready: {exp_ready['filename']} ({exp_ready['row_count']} case row(s))")
    st.download_button(
        label=f"Download {exp_ready['filename']}",
        data=exp_ready["bytes"],
        file_name=exp_ready["filename"],
        mime=exp_ready["mime"],
    )
