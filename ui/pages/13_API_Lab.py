"""API Testing Laboratory — Safe HTTPX Runner, Postman Import & Assertions (SRS v2.0 P4-01..P4-10)."""

from __future__ import annotations

import json

import streamlit as st
from ui.api_client import ApiClientError, get_client, render_sidebar_project_selector

st.set_page_config(page_title="API Lab — TestPilot AI", layout="wide")
client = get_client()
active_project = render_sidebar_project_selector(client)
st.title("API Testing Laboratory (Deterministic — No AI Required)")

try:
    cap = client.get("/api-lab/capability").get("data", {})
except ApiClientError as exc:
    st.error(exc.message)
    st.stop()

if not cap.get("enabled"):
    st.warning(
        "Phase 4 API Testing Laboratory is disabled. Set `ENABLE_API_LAB=true` in `.env` "
        "and restart the API to enable."
    )
    st.stop()

if active_project is None:
    st.info("Create or select a project first in Project Settings.")
    st.stop()

pid = active_project["id"]
try:
    envs = client.get(f"/projects/{pid}/environments").get("data", [])
    requests_list = client.get(f"/projects/{pid}/api-requests").get("data", [])
except ApiClientError as exc:
    st.error(exc.message)
    st.stop()

tab_build, tab_import, tab_runs = st.tabs(
    ["Requests & Execute", "Import / Sync (Postman & OpenAPI)", "Run History & Compare"]
)

with tab_build:
    st.subheader("Create API Request Draft")
    with st.form("create_api_req_form"):
        c1, c2, c3 = st.columns([2, 1, 3])
        r_name = c1.text_input("Request Name", value="Sample Order GET")
        r_method = c2.selectbox("Method", options=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"])
        r_path = c3.text_input("Relative Path", value="/api/orders/sample")
        r_body_raw = st.text_area("JSON Body (mutating methods only, optional)", value="")
        r_secrets_raw = st.text_input(
            "Required Secret Ref Names (comma-separated, never values)", placeholder="auth_bearer"
        )
        r_assertions_raw = st.text_area(
            "Assertions JSON Array",
            value=json.dumps(
                [
                    {"operator": "status_eq", "expected": 200},
                    {"operator": "json_exists", "path": "id"},
                    {"operator": "json_type", "path": "total", "expected": "number"},
                ],
                indent=2,
            ),
        )
        r_allow_mut = st.checkbox("Mark request as mutating (still requires env + approval opt-in)")
        if st.form_submit_button("Save Request Draft"):
            try:
                body_obj = json.loads(r_body_raw) if r_body_raw.strip() else None
                assertions_obj = json.loads(r_assertions_raw) if r_assertions_raw.strip() else []
                secret_refs = [s.strip() for s in r_secrets_raw.split(",") if s.strip()]
                client.post(
                    f"/projects/{pid}/api-requests",
                    json_body={
                        "name": r_name.strip(),
                        "method": r_method,
                        "path": r_path.strip(),
                        "body": body_obj,
                        "secret_refs": secret_refs,
                        "assertions": assertions_obj,
                        "allow_mutations": r_allow_mut,
                    },
                )
                st.success("API request draft saved.")
                st.rerun()
            except json.JSONDecodeError:
                st.error("Body and Assertions must be valid JSON.")
            except ApiClientError as exc:
                st.error(exc.message)

    if requests_list and envs:
        st.divider()
        st.subheader("Approve & Execute Request (Single-Use Approval)")
        req_map = {
            f"{r['display_id']} · {r['method']} {r['path']} (v{r['revision_no']})": r
            for r in requests_list
        }
        env_map = {f"{e['name']} ({e['kind']} · {e['base_url']})": e for e in envs}
        sel_req = req_map[st.selectbox("Request Revision", options=list(req_map.keys()))]
        sel_env = env_map[st.selectbox("Authorized Environment", options=list(env_map.keys()))]

        secret_inputs: dict[str, str] = {}
        for ref in sel_req.get("secret_refs") or []:
            secret_inputs[ref] = st.text_input(
                f"Ephemeral Secret Value for `{ref}` (never stored or logged)",
                type="password",
                key=f"sec_{sel_req['id']}_{ref}",
            )
        approve_mut = st.checkbox(
            "Explicitly approve mutating method for this single run",
            value=False,
            key="approve_mut_cb",
        )
        if st.button("Approve & Send Single Request"):
            try:
                app_res = client.post(
                    f"/projects/{pid}/api-requests/{sel_req['id']}/approve",
                    json_body={
                        "environment_id": sel_env["id"],
                        "allow_mutations": approve_mut,
                    },
                ).get("data", {})
                run_res = client.post(
                    f"/projects/{pid}/api-requests/{sel_req['id']}/run",
                    json_body={
                        "approval_id": app_res["approval_id"],
                        "secrets": {k: v for k, v in secret_inputs.items() if v},
                    },
                    timeout=60.0,
                ).get("data", {})
                st.session_state["last_api_run"] = run_res
            except ApiClientError as exc:
                st.error(exc.message)

    last_run = st.session_state.get("last_api_run")
    if last_run:
        st.divider()
        outcome = str(last_run.get("outcome", "")).upper()
        st.markdown(
            f"**Result**: `[{outcome}]` — `{last_run.get('method')} {last_run.get('resolved_path')}` "
            f"· HTTP `{last_run.get('status_code')}` · `{last_run.get('elapsed_ms')} ms`"
        )
        if last_run.get("error_message"):
            st.warning(last_run["error_message"])
        if last_run.get("assertion_results"):
            st.dataframe(last_run["assertion_results"], use_container_width=True)
        with st.expander("Sanitized Response Headers & Body Excerpt"):
            st.json(last_run.get("sanitized_headers", {}))
            st.code(last_run.get("sanitized_body_excerpt", ""), language="json")

with tab_import:
    st.subheader("Static Import & Idempotent Sync (No Scripts Executed)")
    try:
        collections = client.get(f"/projects/{pid}/api-collections").get("data", [])
    except ApiClientError:
        collections = []
    target_options: dict[str, str | None] = {"(Create new collection)": None}
    for c in collections:
        target_options[f"{c['name']} ({c['source_format']} · {c['id'][:8]})"] = c["id"]

    spec_format = st.radio(
        "Import Format",
        options=["OpenAPI 3.x / Swagger 2.0 JSON", "Postman v2.1 JSON"],
        horizontal=True,
    )
    target_label = st.selectbox(
        "Target Collection (select existing to re-sync & preserve assertions)",
        options=list(target_options.keys()),
    )
    target_col_id = target_options[target_label]
    sync_mode = "sync" if target_col_id else "create"
    name_override = st.text_input("Collection Name Override (optional, new collections)")

    def _render_import_summary(imp: dict) -> None:
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Added", imp.get("added", 0))
        m2.metric("Updated", imp.get("updated", 0))
        m3.metric("Unchanged", imp.get("unchanged", 0))
        m4.metric("Warnings", len(imp.get("warnings", [])))
        st.caption(
            f"Collection: **{imp.get('collection_name')}** (`{imp.get('source_format')}`) · "
            "executed_on_import=False"
        )
        if imp.get("warnings"):
            st.warning("Items skipped or requiring manual review:")
            for w in imp["warnings"]:
                st.write(f"- {w}")
        if imp.get("requests_imported"):
            st.dataframe(imp["requests_imported"], use_container_width=True)

    uploaded = st.file_uploader("Upload JSON spec or collection", type=["json"])
    if uploaded is not None and st.button("Import / Sync Uploaded File"):
        try:
            payload_obj = json.loads(uploaded.getvalue().decode("utf-8"))
            if spec_format.startswith("OpenAPI"):
                imp = client.post(
                    f"/projects/{pid}/api-collections/import-openapi",
                    json_body={
                        "spec": payload_obj,
                        "name_override": name_override,
                        "collection_id": target_col_id,
                        "mode": sync_mode,
                    },
                ).get("data", {})
            else:
                imp = client.post(
                    f"/projects/{pid}/api-collections/import",
                    json_body={
                        "collection": payload_obj,
                        "name_override": name_override,
                        "collection_id": target_col_id,
                        "mode": sync_mode,
                    },
                ).get("data", {})
            _render_import_summary(imp)
        except (UnicodeDecodeError, json.JSONDecodeError):
            st.error("Uploaded file is not valid UTF-8 JSON.")
        except ApiClientError as exc:
            st.error(exc.message)

    st.divider()
    st.markdown(
        "**Fetch OpenAPI JSON from Staging URL** (non-production, `follow_redirects=False`)"
    )
    if envs:
        s_env_map = {f"{e['name']} ({e['kind']} · {e['base_url']})": e["id"] for e in envs}
        c_e1, c_e2 = st.columns([2, 3])
        picked_s_env = c_e1.selectbox(
            "Approved Staging Environment", options=list(s_env_map.keys()), key="oa_env_pick"
        )
        spec_path = c_e2.text_input("Relative Spec Path", value="/openapi.json", key="oa_path")
        if st.button("Fetch OpenAPI JSON from staging URL"):
            try:
                imp = client.post(
                    f"/projects/{pid}/api-collections/sync-openapi-url",
                    json_body={
                        "environment_id": s_env_map[picked_s_env],
                        "spec_path_or_url": spec_path.strip(),
                        "name_override": name_override,
                        "collection_id": target_col_id,
                        "mode": sync_mode,
                    },
                    timeout=30.0,
                ).get("data", {})
                _render_import_summary(imp)
            except ApiClientError as exc:
                st.error(exc.message)
    else:
        st.caption("Configure an authorized non-production environment in Project Settings first.")

with tab_runs:
    st.subheader("API Run History, Comparison & Safe Export")
    try:
        runs = client.get(f"/projects/{pid}/api-runs").get("data", [])
    except ApiClientError as exc:
        st.error(exc.message)
        runs = []

    if not runs:
        st.info("No API runs recorded yet.")
    else:
        for r in runs[:15]:
            with st.expander(f"[{r['outcome'].upper()}] {r['summary']} ({r['id'][:8]})"):
                st.caption(f"State: `{r['state']}` · Created: `{r['created_at']}`")
                if r.get("results"):
                    st.dataframe(r["results"][0].get("assertions", []), use_container_width=True)
                try:
                    csv_bytes = client.download(f"/projects/{pid}/api-runs/{r['id']}/export")
                    st.download_button(
                        "Download Redacted CSV Report",
                        data=csv_bytes,
                        file_name=f"api_run_{r['id'][:8]}.csv",
                        mime="text/csv",
                        key=f"dl_{r['id']}",
                    )
                except ApiClientError:
                    st.caption("Export unavailable.")

        if len(runs) >= 2:
            st.divider()
            run_map = {f"{r['id'][:8]} · {r['summary']}": r["id"] for r in runs}
            c1, c2 = st.columns(2)
            base_id = run_map[c1.selectbox("Baseline Run", options=list(run_map.keys()), index=1)]
            curr_id = run_map[c2.selectbox("Current Run", options=list(run_map.keys()), index=0)]
            if st.button("Compare Runs"):
                try:
                    cmp_res = client.post(
                        f"/projects/{pid}/api-runs/compare",
                        json_body={"baseline_run_id": base_id, "current_run_id": curr_id},
                    ).get("data", {})
                    st.dataframe(cmp_res.get("diffs", []), use_container_width=True)
                except ApiClientError as exc:
                    st.error(exc.message)
