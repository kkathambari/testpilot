"""Requirements & source document extraction/analysis page (FR-102, FR-103)."""

from __future__ import annotations

import streamlit as st
from ui.api_client import ApiClientError, get_client, render_sidebar_project_selector, status_badge

st.set_page_config(page_title="Requirements — TestPilot AI", layout="wide")
client = get_client()
active_project = render_sidebar_project_selector(client)
st.title("Requirements & Sources")

if active_project is None:
    st.info("Create or select a project first in Project Settings.")
    st.stop()

pid = active_project["id"]
tab_sources, tab_analyze, tab_reqs = st.tabs(
    ["1. Sources (Paste / Upload)", "2. AI Analysis", "3. Saved Requirements"]
)

with tab_sources:
    col1, col2 = st.columns(2)
    with col1:
        st.subheader("Paste Requirement / User Story")
        with st.form("paste_source_form"):
            s_name = st.text_input("Source Name", value="user_story.md")
            s_text = st.text_area("Requirement Text (UTF-8)", height=220)
            if st.form_submit_button("Save Pasted Source"):
                try:
                    client.post(
                        f"/projects/{pid}/sources/paste",
                        json_body={"filename": s_name, "text": s_text},
                    )
                    st.success("Source saved locally.")
                    st.rerun()
                except ApiClientError as exc:
                    st.error(exc.message)

    with col2:
        st.subheader("Upload Document (.txt, .md, text .pdf, .docx)")
        uploaded = st.file_uploader(
            "Select permitted requirement file",
            type=["txt", "md", "markdown", "pdf", "docx"],
        )
        if uploaded is not None and st.button("Extract & Save Document"):
            try:
                client.post(
                    f"/projects/{pid}/sources/upload",
                    files={
                        "file": (
                            uploaded.name,
                            uploaded.getvalue(),
                            uploaded.type or "application/octet-stream",
                        )
                    },
                )
                st.success(f"Extracted and saved '{uploaded.name}'.")
                st.rerun()
            except ApiClientError as exc:
                st.error(exc.message)

    st.divider()
    st.subheader("Saved Source Documents")
    try:
        sources = client.get(f"/projects/{pid}/sources").get("data", [])
    except ApiClientError as exc:
        st.error(exc.message)
        sources = []
    if not sources:
        st.caption("No source documents yet.")
    for src in sources:
        with st.expander(
            f"{src['filename']} (rev {src['revision_no']}) — {src['mime_type']} · {src['size_bytes']} bytes"
        ):
            st.caption(f"Source ID: `{src['id']}` · SHA-256: `{src['sha256'][:16]}...`")
            st.text_area(
                "Extracted Text Preview",
                value=src["extracted_text"][:5000],
                height=160,
                disabled=True,
                key=f"preview_{src['id']}",
            )

with tab_analyze:
    st.subheader("Analyze Sources into Structured QA Insights")
    st.caption("AI output always marks ambiguities as assumptions/questions—never as facts.")
    try:
        sources = client.get(f"/projects/{pid}/sources").get("data", [])
    except ApiClientError:
        sources = []
    if not sources:
        st.info("Add a source document first.")
    else:
        src_map = {f"{s['filename']} (rev {s['revision_no']})": s["id"] for s in sources}
        chosen = st.multiselect("Select Source Documents", options=list(src_map.keys()))
        focus = st.text_input(
            "Analysis Focus (optional)", placeholder="Validation rules, edge cases, auth"
        )
        if st.button("Run AI Analysis"):
            if not chosen:
                st.warning("Select at least one source document.")
            else:
                try:
                    submitted = client.post(
                        f"/projects/{pid}/ai/analyze",
                        json_body={"source_ids": [src_map[k] for k in chosen], "focus": focus},
                    ).get("data", {})
                    st.session_state["last_analyze_job"] = submitted["job_id"]
                    st.info(f"Analysis job queued: `{submitted['job_id']}`")
                except ApiClientError as exc:
                    st.error(exc.message)

    job_id = st.session_state.get("last_analyze_job")
    if job_id:
        try:
            job = client.get(f"/jobs/{job_id}").get("data", {})
            st.write(
                f"Job `{job_id}`: {status_badge(job['state'])} — {job.get('progress_message', '')}"
            )
            if st.button("Refresh Analysis Job"):
                st.rerun()
            if job.get("state") == "failed":
                st.error(job.get("error_message") or "Analysis job failed.")
            elif job.get("state") == "succeeded":
                out = job.get("output", {})
                st.success(f"Analysis complete (model: `{out.get('model_tag', '')}`).")
                if out.get("validation_warnings"):
                    for w in out["validation_warnings"]:
                        st.warning(w)
                col_a, col_b = st.columns(2)
                with col_a:
                    st.markdown("**Workflows**")
                    st.write(out.get("workflows", []))
                    st.markdown("**Roles**")
                    st.write(out.get("roles", []))
                    st.markdown("**Preconditions**")
                    st.write(out.get("preconditions", []))
                    st.markdown("**Business Rules**")
                    st.write(out.get("business_rules", []))
                with col_b:
                    st.markdown("**Dependencies**")
                    st.write(out.get("dependencies", []))
                    st.markdown("**Risk Areas**")
                    st.write(out.get("risk_areas", []))
                    st.markdown("**Missing Questions**")
                    st.write(out.get("missing_questions", []))
                    st.markdown("**Assumptions**")
                    st.write(out.get("assumptions", []))

                st.markdown("#### Candidate Requirements (Review & Save)")
                for idx, item in enumerate(out.get("requirements", [])):
                    with st.expander(f"Candidate: {item.get('title')}"):
                        st.write(item.get("content", ""))
                        st.caption(f"Locator: {item.get('source_locator', '')}")
                        if st.button("Save as Requirement", key=f"save_cand_{job_id}_{idx}"):
                            try:
                                client.post(
                                    f"/projects/{pid}/requirements",
                                    json_body={
                                        "title": item.get("title", "Requirement"),
                                        "content": item.get("content", ""),
                                        "source_locator": item.get("source_locator", ""),
                                        "assumptions": item.get("assumptions", []),
                                        "questions": item.get("questions", []),
                                        "roles": out.get("roles", []),
                                        "preconditions": out.get("preconditions", []),
                                        "business_rules": out.get("business_rules", []),
                                        "dependencies": out.get("dependencies", []),
                                        "risk_areas": out.get("risk_areas", []),
                                    },
                                )
                                st.success("Saved to project requirements.")
                            except ApiClientError as exc:
                                st.error(exc.message)
        except ApiClientError as exc:
            st.error(exc.message)

with tab_reqs:
    st.subheader("Create / Edit Normalized Requirements")
    try:
        modules = client.get(f"/projects/{pid}/modules").get("data", [])
        sources = client.get(f"/projects/{pid}/sources").get("data", [])
    except ApiClientError:
        modules, sources = [], []
    with st.expander("Add Requirement Manually"):
        with st.form("create_req_form"):
            r_title = st.text_input("Title", placeholder="User login validation")
            r_content = st.text_area("Normalized Requirement Content", height=140)
            mod_options = {"(None)": None, **{m["name"]: m["id"] for m in modules}}
            r_mod = st.selectbox("Module", list(mod_options.keys()))
            src_options = {
                "(None)": None,
                **{f"{s['filename']} (rev {s['revision_no']})": s["id"] for s in sources},
            }
            r_src = st.selectbox("Source Document", list(src_options.keys()))
            r_loc = st.text_input("Source Locator", placeholder="Section 2.1")
            r_questions = st.text_area("Open Questions (one per line)")
            if st.form_submit_button("Create Requirement"):
                try:
                    created = client.post(
                        f"/projects/{pid}/requirements",
                        json_body={
                            "title": r_title,
                            "content": r_content,
                            "module_id": mod_options[r_mod],
                            "source_document_id": src_options[r_src],
                            "source_locator": r_loc,
                            "questions": [q.strip() for q in r_questions.splitlines() if q.strip()],
                        },
                    ).get("data", {})
                    st.success(f"Created {created['display_id']}.")
                    st.rerun()
                except ApiClientError as exc:
                    st.error(exc.message)

    try:
        reqs = client.get(f"/projects/{pid}/requirements").get("data", [])
    except ApiClientError as exc:
        st.error(exc.message)
        reqs = []
    if not reqs:
        st.caption("No requirements saved yet.")
    for req in reqs:
        with st.expander(f"{req['display_id']} (rev {req['revision_no']}) — {req['title']}"):
            st.write(req["content"])
            if req.get("questions"):
                st.warning("Open Questions: " + "; ".join(req["questions"]))
            if req.get("assumptions"):
                st.info("Assumptions: " + "; ".join(req["assumptions"]))
            with st.form(f"edit_req_{req['id']}"):
                new_title = st.text_input("Title", value=req["title"])
                new_content = st.text_area(
                    "Content (creates new revision)", value=req["content"], height=100
                )
                if st.form_submit_button("Save New Revision"):
                    try:
                        client.patch(
                            f"/projects/{pid}/requirements/{req['id']}",
                            json_body={
                                "expected_version": req["version"],
                                "title": new_title,
                                "content": new_content,
                            },
                        )
                        st.success("New requirement revision saved.")
                        st.rerun()
                    except ApiClientError as exc:
                        st.error(exc.message)
