"""Findings Review Queue — Objective Observations & Assertion Failures (SRS v2.0 P2-09)."""

from __future__ import annotations

import streamlit as st
from ui.api_client import ApiClientError, get_client, render_sidebar_project_selector

st.set_page_config(page_title="Findings — TestPilot AI", layout="wide")
client = get_client()
active_project = render_sidebar_project_selector(client)
st.title("Findings Review Queue")
st.caption(
    "Heuristic/observed anomalies remain candidates (NEW) until a tester reviews them. "
    "Runner/environment issues are labeled separately from assertion failures."
)

try:
    cap = client.get("/browser/capability").get("data", {})
except ApiClientError as exc:
    st.error(exc.message)
    st.stop()

if not cap.get("enabled"):
    st.warning(
        "Phase 2 is disabled. Set `ENABLE_BROWSER=true` in `.env` to review browser findings."
    )
    st.stop()
if active_project is None:
    st.info("Create or select a project first in Project Settings.")
    st.stop()

pid = active_project["id"]
status_pick = st.selectbox(
    "Filter Status",
    [
        "ALL",
        "NEW",
        "CONFIRMED",
        "FALSE_POSITIVE",
        "NEEDS_CLARIFICATION",
        "NEEDS_REVIEW",
        "REJECTED",
        "DUPLICATE",
    ],
)
params = {} if status_pick == "ALL" else {"status_filter": status_pick}

try:
    findings = client.get(f"/projects/{pid}/findings", params=params).get("data", [])
except ApiClientError as exc:
    st.error(exc.message)
    st.stop()

if not findings:
    st.caption("No findings match the current filter.")
    st.stop()

for f in findings:
    with st.expander(
        f"[{f['status']}] {f['display_id']} — {f['title']} ({f['category']} · {f['confidence_label']})"
    ):
        st.write(
            f"**Rule:** `{f['rule_id']}` · **Severity (suspected):** {f['suspected_severity']} · **Confidence:** `{f['confidence_label']}`"
        )
        if f.get("element_selector"):
            st.write(f"**Element Selector:** `{f['element_selector']}`")
        st.write(f"**Actual:** {f['actual']}")
        st.write(f"**Expected:** {f['expected'] or '(Not specified — clarification needed)'}")
        if f.get("rationale"):
            st.write(f"**Detection Rationale:** {f['rationale']}")
        if f.get("repro_steps"):
            st.markdown("**Manual Reproduction Steps:**")
            for idx, step in enumerate(f["repro_steps"], 1):
                st.write(f"{idx}. {step}")
        if f.get("expected_source"):
            st.caption(f"Expected source: `{f['expected_source']}`")
        if f.get("evidence_key"):
            try:
                blob = client.download(f"/projects/{pid}/evidence/{f['evidence_key']}")
                st.image(blob, caption=f"Evidence {f['evidence_key']}", width=640)
            except ApiClientError:
                st.caption("Evidence preview unavailable.")
        with st.form(f"rev_fnd_{f['id']}"):
            new_status = st.selectbox(
                "Review Status",
                [
                    "NEW",
                    "CONFIRMED",
                    "FALSE_POSITIVE",
                    "NEEDS_CLARIFICATION",
                    "NEEDS_REVIEW",
                    "REJECTED",
                    "DUPLICATE",
                ],
            )
            note = st.text_input("Review Note", value=f.get("review_note", ""))
            if st.form_submit_button("Save Review"):
                try:
                    client.post(
                        f"/projects/{pid}/findings/{f['id']}/review",
                        json_body={
                            "expected_version": f["version"],
                            "status": new_status,
                            "review_note": note,
                        },
                    )
                    st.success("Finding updated.")
                    st.rerun()
                except ApiClientError as exc:
                    st.error(exc.message)
