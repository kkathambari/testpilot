"""Test Design — AI draft generation and human review queue (FR-104, FR-105)."""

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

st.set_page_config(page_title="Test Design — TestPilot AI", layout="wide")
client = get_client()
active_project = render_sidebar_project_selector(client)
st.title("Test Design (AI Drafts & Review)")
st.warning(
    "**EXPERIMENTAL AI DRAFTING** — Local AI test generation has **not yet passed NFR-07** "
    "(≥80% usable on 30 live cases). Review every draft carefully against confirmed requirements, "
    "or author test cases manually on the **Test Cases** page (works fully offline)."
)

if active_project is None:
    st.info("Create or select a project first in Project Settings.")
    st.stop()

pid = active_project["id"]

try:
    reqs = client.get(f"/projects/{pid}/requirements").get("data", [])
except ApiClientError as exc:
    st.error(exc.message)
    reqs = []

st.subheader("Generate Scenario / Test Case Drafts")
if not reqs:
    st.warning(
        "Create at least one requirement on the Requirements page before generating test cases."
    )
else:
    req_map = {
        f"{r['display_id']} — {r['title']} (rev {r['revision_no']})": r["current_revision_id"]
        for r in reqs
    }
    with st.form("gen_cases_form"):
        selected_reqs = st.multiselect("Target Requirement Revisions", options=list(req_map.keys()))
        selected_types = st.multiselect(
            "Testing Techniques", options=CASE_TYPES, default=["positive", "negative", "boundary"]
        )
        max_cases = st.slider(
            "Max cases per job (default 2 for CPU stability)", min_value=1, max_value=10, value=2
        )
        instructions = st.text_area(
            "Additional instructions (optional)",
            placeholder="Focus on edge values and clear error messages.",
        )
        if st.form_submit_button("Generate Draft Cases"):
            if not selected_reqs:
                st.warning("Select at least one requirement.")
            else:
                try:
                    data = client.post(
                        f"/projects/{pid}/ai/test-cases",
                        json_body={
                            "requirement_revision_ids": [req_map[k] for k in selected_reqs],
                            "types": selected_types or ["positive"],
                            "max_cases": max_cases,
                            "instructions": instructions,
                        },
                    ).get("data", {})
                    st.session_state["last_gen_job"] = data["job_id"]
                    st.info(f"Generation job queued: `{data['job_id']}`")
                except ApiClientError as exc:
                    st.error(exc.message)

gen_job_id = st.session_state.get("last_gen_job")
if gen_job_id:
    try:
        job = client.get(f"/jobs/{gen_job_id}").get("data", {})
        st.write(
            f"Job `{gen_job_id}`: {status_badge(job['state'])} — {job.get('progress_message', '')}"
        )
        c1, c2 = st.columns([1, 1])
        if c1.button("Refresh Generation Job"):
            st.rerun()
        if job["state"] in {"queued", "running"} and c2.button("Cancel Job"):
            client.post(f"/jobs/{gen_job_id}/cancel")
            st.rerun()
        if job["state"] == "failed":
            st.error(job.get("error_message") or "Generation failed.")
        elif job["state"] == "succeeded":
            out = job.get("output", {})
            req_n = int(out.get("requested_count", out.get("count", 0)))
            ret_n = int(out.get("returned_count", out.get("count", 0)))
            fail_n = int(out.get("failed_count", max(0, req_n - ret_n)))
            pver = out.get("prompt_version", "—")
            if out.get("batch_status") == "incomplete" or fail_n > 0:
                st.warning(
                    f"**INCOMPLETE BATCH** (prompt `{pver}`, model `{out.get('model_tag', '')}`): "
                    f"returned **{ret_n} / {req_n}** requested case(s); **{fail_n}** missing/failed. "
                    f"Created: {', '.join(out.get('draft_display_ids', []))}"
                )
            else:
                st.success(
                    f"Generated **{ret_n} / {req_n}** draft case(s) "
                    f"(prompt `{pver}`, model `{out.get('model_tag', '')}`): "
                    f"{', '.join(out.get('draft_display_ids', []))}"
                )
            for warn in out.get("validation_warnings", []):
                st.warning(warn)
            if out.get("duplicate_warnings"):
                st.warning(
                    f"Potential duplicates detected for: {', '.join(out['duplicate_warnings'].keys())}"
                )
    except ApiClientError as exc:
        st.error(exc.message)

st.divider()
st.subheader("Draft Review Queue")
st.caption(
    "AI drafts are NOT approved until you review and click Approve. Discarded drafts never become approved cases."
)

try:
    drafts = client.get(f"/projects/{pid}/cases", params={"lifecycle": "draft", "limit": 100}).get(
        "data", []
    )
except ApiClientError as exc:
    st.error(exc.message)
    drafts = []

if not drafts:
    st.caption("No draft test cases waiting for review.")
else:
    col_ba, col_bd, col_dup = st.columns([1, 1, 2])
    confirm_dup = col_dup.checkbox("Confirm override if duplicate warning appears")
    if col_ba.button("Approve All Visible Drafts"):
        res = client.post(
            f"/projects/{pid}/cases/bulk-action",
            json_body={
                "action": "approve",
                "items": [{"case_id": d["id"], "expected_version": d["version"]} for d in drafts],
                "confirm_duplicate": confirm_dup,
            },
        ).get("data", {})
        st.success(
            f"Approved: {len(res.get('succeeded', []))}, Failed: {len(res.get('failed', []))}"
        )
        if res.get("failed"):
            st.warning(str(res["failed"]))
        st.rerun()
    if col_bd.button("Discard All Visible Drafts"):
        res = client.post(
            f"/projects/{pid}/cases/bulk-action",
            json_body={
                "action": "discard",
                "items": [{"case_id": d["id"], "expected_version": d["version"]} for d in drafts],
            },
        ).get("data", {})
        st.info(f"Discarded: {len(res.get('succeeded', []))}")
        st.rerun()

    for case in drafts:
        req_str = ", ".join(case.get("requirement_ids", [])) or "EXPLORATORY"
        prov = case.get("provenance") or {}
        c_status = str(prov.get("consistency_status") or "OK")
        flag_prefix = f"[{c_status}] " if c_status != "OK" else ""
        exp_label = " [EXPLORATORY]" if prov.get("is_exploratory") else ""
        with st.expander(
            f"{flag_prefix}{status_badge(case['lifecycle'])}{exp_label} {case['display_id']} — "
            f"{case['title']} ({case['case_type']} / {case['priority']} · {req_str})"
        ):
            if c_status == "BLOCKED":
                st.error("Requirement consistency check: BLOCKED (direct contradiction detected).")
            elif c_status == "NEEDS_REQUIREMENT_CLARIFICATION":
                st.warning("Requirement consistency check: NEEDS_REQUIREMENT_CLARIFICATION.")
            for issue in prov.get("consistency_issues") or []:
                st.caption(
                    f"- **{issue.get('code')}** ({issue.get('requirement_id')}): {issue.get('message')} | "
                    f"Conflicting req: *{issue.get('conflicting_requirement')}* | "
                    f"Generated expected: *{issue.get('generated_expected')}*"
                )
            if prov.get("test_objective"):
                st.write(
                    f"**Objective:** {prov['test_objective']} · **Technique:** `{prov.get('test_technique', '')}`"
                )
            st.write(f"**Expected Summary:** {case['expected_summary']}")
            if prov.get("confirmed_facts"):
                st.write("**Confirmed Facts:** " + "; ".join(prov["confirmed_facts"]))
            if case.get("preconditions"):
                st.write("**Preconditions:** " + "; ".join(case["preconditions"]))
            if case.get("assumptions"):
                st.info("Assumptions: " + "; ".join(case["assumptions"]))
            if case.get("questions"):
                st.warning("Unanswered Questions / Flags: " + "; ".join(case["questions"]))
            st.table(
                [
                    {
                        "Step": idx,
                        "Action": step.get("action", ""),
                        "Data Ref": step.get("data_ref") or "",
                        "Expected": step.get("expected", ""),
                    }
                    for idx, step in enumerate(case.get("steps", []), start=1)
                ]
            )
            a_col, d_col = st.columns(2)
            if a_col.button("Approve", key=f"approve_{case['id']}"):
                try:
                    client.post(
                        f"/projects/{pid}/cases/{case['id']}/approve",
                        json_body={
                            "expected_version": case["version"],
                            "confirm_duplicate": confirm_dup,
                        },
                    )
                    st.success(f"Approved {case['display_id']}.")
                    st.rerun()
                except ApiClientError as exc:
                    st.error(exc.message)
            if d_col.button("Discard Draft", key=f"discard_{case['id']}"):
                try:
                    client.post(
                        f"/projects/{pid}/cases/{case['id']}/discard",
                        json_body={"expected_version": case["version"]},
                    )
                    st.info(f"Discarded {case['display_id']}.")
                    st.rerun()
                except ApiClientError as exc:
                    st.error(exc.message)
