"""Input Validation Matrix — Benign Non-Submitting Field Testing (SRS v2.0 P3-06..P3-08)."""

from __future__ import annotations

import streamlit as st
from ui.api_client import ApiClientError, get_client, render_sidebar_project_selector

st.set_page_config(page_title="Input Validation — TestPilot AI", layout="wide")
client = get_client()
active_project = render_sidebar_project_selector(client)
st.title("Input Validation Matrix (Non-Submitting by Default)")
st.caption(
    "Generates finite benign test inputs strictly from observed/approved constraints "
    "(never invents unstated limits; preserves Tamil Unicode & ordinary symbols). "
    "Form submission is blocked here and requires explicit Workflow approval."
)

try:
    cap = client.get("/inspections/capability").get("data", {})
except ApiClientError as exc:
    st.error(exc.message)
    st.stop()

if not cap.get("enabled"):
    st.warning(
        "Phase 3 checks are disabled. Set `ENABLE_UI_CHECKS=true` in `.env` and restart the API."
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
    st.stop()

with st.form("field_matrix_form"):
    c1, c2 = st.columns(2)
    field_name = c1.text_input("Field Name", value="customer_name")
    input_type = c2.selectbox("Input Type", options=["text", "textarea", "number", "email"])
    c3, c4, c5 = st.columns(3)
    req_choice = c3.selectbox(
        "Required Constraint", options=["Unspecified", "Required (true)", "Optional (false)"]
    )
    min_len = c4.number_input("minlength (0 = unspecified)", min_value=0, max_value=5000, value=0)
    max_len = c5.number_input("maxlength (0 = unspecified)", min_value=0, max_value=5000, value=100)
    c6, c7, c8 = st.columns(3)
    use_num_bounds = c6.checkbox("Specify Numeric Min/Max", value=(input_type == "number"))
    min_num = c7.number_input("min (number)", value=1)
    max_num = c8.number_input("max (number)", value=99)
    constraint_src = st.selectbox(
        "Constraint Source", options=["html_attribute", "approved_business_rule"]
    )
    st.divider()
    env_label = ""
    target_url = ""
    field_selector = st.text_input(
        "CSS Selector (for live non-submitting run)", value="#customer_name"
    )
    if envs:
        env_map = {f"{e['name']} ({e['kind']} · {e['base_url']})": e for e in envs}
        env_label = st.selectbox("Authorized Environment", options=list(env_map.keys()))
        target_url = st.text_input(
            "Approved Form Page URL",
            value=f"{env_map[env_label]['base_url'].rstrip('/')}/orders/create",
        )
    else:
        env_map = {}

    b1, b2 = st.columns(2)
    fm_reuse_auth = st.checkbox(
        "Reuse saved staging login state (in-memory only, non-production)",
        value=False,
    )
    do_preview = b1.form_submit_button("Preview Matrix")
    do_run = b2.form_submit_button("Run Non-Submitting Check")

required_val = None if req_choice == "Unspecified" else (req_choice == "Required (true)")
payload = {
    "field_name": field_name.strip(),
    "input_type": input_type,
    "required": required_val,
    "min_length": int(min_len) if int(min_len) > 0 and input_type in {"text", "textarea"} else None,
    "max_length": int(max_len) if int(max_len) > 0 and input_type in {"text", "textarea"} else None,
    "min_num": int(min_num) if use_num_bounds and input_type == "number" else None,
    "max_num": int(max_num) if use_num_bounds and input_type == "number" else None,
    "constraint_source": constraint_src,
}

if do_preview:
    try:
        cases = (
            client.post(f"/projects/{pid}/fields/matrix", json_body=payload)
            .get("data", {})
            .get("cases", [])
        )
        st.session_state["last_matrix_preview"] = cases
        st.success(f"Generated {len(cases)} deterministic input cases.")
    except ApiClientError as exc:
        st.error(exc.message)

if do_run:
    if not envs:
        st.error("Configure an authorized non-production environment first.")
    else:
        try:
            run_res = client.post(
                f"/projects/{pid}/fields/run",
                json_body={
                    **payload,
                    "environment_id": env_map[env_label]["id"],
                    "url": target_url.strip(),
                    "field_selector": field_selector.strip(),
                    "allow_submit": False,
                    "reuse_auth_state": fm_reuse_auth,
                },
                timeout=90.0,
            ).get("data", {})
            st.session_state["last_matrix_run"] = run_res
            cnt = run_res.get("counts", {})
            st.success(
                f"Completed (submitted=False): PASS={cnt.get('pass', 0)}, "
                f"FAIL={cnt.get('fail', 0)}, CANDIDATE={cnt.get('candidate', 0)}."
            )
        except ApiClientError as exc:
            st.error(exc.message)

if st.session_state.get("last_matrix_preview"):
    st.subheader("Matrix Preview")
    st.dataframe(st.session_state["last_matrix_preview"], use_container_width=True)

if st.session_state.get("last_matrix_run"):
    st.subheader("Live Non-Submitting Outcomes")
    run_out = st.session_state["last_matrix_run"]
    st.dataframe(run_out.get("outcomes", []), use_container_width=True)
    if run_out.get("findings_created"):
        st.info(f"Candidate finding(s) created: {', '.join(run_out['findings_created'])}")
