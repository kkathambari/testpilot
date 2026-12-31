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
st.title("Test Design (Deterministic & AI Drafts)")
st.info(
    "**Deterministic mode is the default** (instant, 100% offline, EP/BVA/state-transitions/decision tables/"
    "pairwise — zero LLM required). Optional Ollama-assisted drafting remains **EXPERIMENTAL** (NFR-07 unmet). "
    "All generated cases require human review before approval."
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
    gen_mode = st.radio(
        "Generation Mode",
        options=["deterministic", "ollama", "hybrid"],
        format_func=lambda m: {
            "deterministic": "Deterministic (Default — EP, BVA, State Transitions, Offline)",
            "ollama": "Ollama-assisted (EXPERIMENTAL — requires local Ollama)",
            "hybrid": "Hybrid (Deterministic + optional Ollama enrichment)",
        }[m],
        horizontal=True,
    )
    with st.form("gen_cases_form"):
        selected_reqs = st.multiselect("Target Requirement Revisions", options=list(req_map.keys()))
        selected_types = st.multiselect(
            "Testing Techniques", options=CASE_TYPES, default=["positive", "negative", "boundary"]
        )
        max_cases = st.slider(
            "Max cases per requirement / job", min_value=1, max_value=10, value=6
        )
        instructions = st.text_area(
            "Additional instructions (optional, Ollama/Hybrid modes)",
            placeholder="Focus on edge values and clear error messages.",
        )
        with st.expander("Optional: Decision Table & Pairwise Inputs (Deterministic)"):
            dt_raw = st.text_input(
                "Decision conditions (comma-separated, max 4)",
                placeholder="Cart non-empty, Address valid, Stock available",
            )
            pw_raw = st.text_area(
                "Pairwise dimensions JSON",
                placeholder='{"viewport": ["desktop", "mobile"], "role": ["guest", "member"]}',
            )
        if st.form_submit_button("Generate Preview Cases"):
            if not selected_reqs:
                st.warning("Select at least one requirement.")
            else:
                dt_conds = [c.strip() for c in dt_raw.split(",") if c.strip()]
                pw_dims: dict[str, list[str]] = {}
                if pw_raw.strip():
                    import json as _json

                    try:
                        parsed_pw = _json.loads(pw_raw)
                        if isinstance(parsed_pw, dict):
                            pw_dims = {
                                str(k): [str(v) for v in vals]
                                for k, vals in parsed_pw.items()
                                if isinstance(vals, list)
                            }
                    except _json.JSONDecodeError:
                        st.error("Pairwise dimensions must be valid JSON.")
                        st.stop()
                try:
                    resp = client.post(
                        f"/projects/{pid}/design/generate",
                        json_body={
                            "requirement_revision_ids": [req_map[k] for k in selected_reqs],
                            "mode": gen_mode,
                            "types": selected_types or ["positive"],
                            "max_cases_per_req": max_cases,
                            "instructions": instructions,
                            "decision_conditions": dt_conds,
                            "pairwise_dimensions": pw_dims,
                            "save_as_drafts": False,
                        },
                    ).get("data", {})
                    st.session_state["last_det_preview"] = resp
                    if resp.get("queued_job_id"):
                        st.session_state["last_gen_job"] = resp["queued_job_id"]
                        st.info(f"AI job queued: `{resp['queued_job_id']}`")
                    if resp.get("ai_note"):
                        st.warning(resp["ai_note"])
                    if resp.get("preview_cases"):
                        st.success(
                            f"Generated {len(resp['preview_cases'])} deterministic preview case(s) — review, edit, and save below."
                        )
                except ApiClientError as exc:
                    st.error(exc.message)

det_preview = st.session_state.get("last_det_preview")
if det_preview and det_preview.get("preview_cases"):
    st.subheader("Deterministic Preview (Edit Before Saving to Draft Queue)")
    edited_to_save: list[dict] = []
    for idx, pc in enumerate(det_preview["preview_cases"]):
        with st.expander(
            f"[{pc.get('test_technique')}] {', '.join(pc.get('requirement_refs', []))} — {pc['title']} ({pc['priority']})"
        ):
            keep = st.checkbox("Include when saving drafts", value=True, key=f"det_keep_{idx}")
            e_title = st.text_input("Title", value=pc["title"], key=f"det_title_{idx}")
            e_pri = st.selectbox(
                "Priority",
                options=["P0", "P1", "P2", "P3"],
                index=["P0", "P1", "P2", "P3"].index(pc["priority"])
                if pc["priority"] in {"P0", "P1", "P2", "P3"}
                else 2,
                key=f"det_pri_{idx}",
            )
            e_exp = st.text_area(
                "Expected Summary", value=pc["expected_summary"], key=f"det_exp_{idx}"
            )
            st.caption(
                f"Source: `{pc.get('provenance', 'deterministic')}` · Confidence: `{pc.get('confidence')}` · "
                f"Consistency: `{pc.get('consistency_status', 'OK')}`"
            )
            if pc.get("unanswered_questions"):
                st.warning("Unanswered questions: " + "; ".join(pc["unanswered_questions"]))
            if keep:
                edited_to_save.append(
                    {
                        "title": e_title,
                        "case_type": pc["type"],
                        "priority": e_pri,
                        "preconditions": pc.get("preconditions", []),
                        "steps": pc.get("steps", []),
                        "expected_summary": e_exp,
                        "requirement_revision_ids": [pc["requirement_revision_id"]],
                        "assumptions": pc.get("assumptions", []),
                        "questions": pc.get("unanswered_questions", []),
                        "test_technique": pc.get("test_technique", "deterministic"),
                        "confidence": pc.get("confidence", "deterministic_high"),
                        "provenance_source": "deterministic",
                        "test_objective": pc.get("test_objective", ""),
                        "confirmed_facts": pc.get("confirmed_facts", []),
                        "confirm_duplicate": True,
                    }
                )
    if st.button("Save Selected Preview Cases as Drafts"):
        try:
            saved_out = client.post(
                f"/projects/{pid}/design/save-drafts",
                json_body={"cases": edited_to_save},
            ).get("data", {})
            st.success(f"Saved {saved_out.get('count', 0)} draft case(s) to the Review Queue.")
            st.session_state.pop("last_det_preview", None)
            st.rerun()
        except ApiClientError as exc:
            st.error(exc.message)
    if det_preview.get("decision_tables"):
        st.markdown("**Decision Table Rules**")
        st.dataframe(det_preview["decision_tables"], use_container_width=True)
    if det_preview.get("pairwise_matrix"):
        st.markdown("**Pairwise Covering Array**")
        st.dataframe(det_preview["pairwise_matrix"], use_container_width=True)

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
