"""Project settings, modules, environments, builds, and safe delete (FR-101)."""

from __future__ import annotations

import streamlit as st
from ui.api_client import ApiClientError, get_client, render_sidebar_project_selector

st.set_page_config(page_title="Project Settings — TestPilot AI", layout="wide")
client = get_client()
active_project = render_sidebar_project_selector(client)

st.title("Project Settings")

with st.expander("Create New Project", expanded=active_project is None):
    with st.form("create_project_form"):
        name = st.text_input("Project Name", placeholder="Sample Shop QA")
        key = st.text_input("Project Key (2–32 chars, unique)", placeholder="SHOP")
        description = st.text_area("Description", placeholder="Authorized synthetic QA workspace.")
        timezone = st.text_input("Display Timezone (IANA)", value="Asia/Kolkata")
        policy_note = st.text_area(
            "Data Policy / Authorization Note", placeholder="Synthetic data only."
        )
        ack = st.checkbox(
            "I confirm this project uses authorized non-production/synthetic targets."
        )
        submitted = st.form_submit_button("Create Project")
        if submitted:
            try:
                created = client.post(
                    "/projects",
                    json_body={
                        "name": name,
                        "key": key,
                        "description": description,
                        "timezone": timezone,
                        "data_policy_note": policy_note,
                        "scope_acknowledged": ack,
                    },
                ).get("data", {})
                st.session_state["active_project_id"] = created["id"]
                st.success(f"Created project {created['key']} — {created['name']}.")
                st.rerun()
            except ApiClientError as exc:
                st.error(exc.message)

if active_project is None:
    st.stop()

pid = active_project["id"]
tab_general, tab_modules, tab_envs, tab_danger = st.tabs(
    ["General", "Modules", "Environments & Builds", "Archive / Delete"]
)

with tab_general:
    with st.form("update_project_form"):
        u_name = st.text_input("Name", value=active_project["name"])
        u_desc = st.text_area("Description", value=active_project.get("description", ""))
        u_tz = st.text_input("Timezone", value=active_project.get("timezone", "Asia/Kolkata"))
        u_policy = st.text_area(
            "Data Policy Note", value=active_project.get("data_policy_note", "")
        )
        u_ack = st.checkbox(
            "Scope & authorization acknowledged",
            value=bool(active_project.get("scope_acknowledged")),
        )
        if st.form_submit_button("Save Changes"):
            try:
                client.patch(
                    f"/projects/{pid}",
                    json_body={
                        "expected_version": active_project["version"],
                        "name": u_name,
                        "description": u_desc,
                        "timezone": u_tz,
                        "data_policy_note": u_policy,
                        "scope_acknowledged": u_ack,
                    },
                )
                st.success("Project updated.")
                st.rerun()
            except ApiClientError as exc:
                st.error(exc.message)

with tab_modules:
    st.subheader("Modules")
    try:
        modules = client.get(f"/projects/{pid}/modules").get("data", [])
    except ApiClientError as exc:
        st.error(exc.message)
        modules = []
    if modules:
        st.dataframe(
            [{"Name": m["name"], "Description": m["description"], "ID": m["id"]} for m in modules],
            use_container_width=True,
        )
    else:
        st.caption("No modules yet.")
    with st.form("add_module_form"):
        m_name = st.text_input("New Module Name", placeholder="Checkout")
        m_desc = st.text_input("Module Description", placeholder="Cart, coupons, and checkout flow")
        if st.form_submit_button("Add Module"):
            try:
                client.post(
                    f"/projects/{pid}/modules", json_body={"name": m_name, "description": m_desc}
                )
                st.success("Module created.")
                st.rerun()
            except ApiClientError as exc:
                st.error(exc.message)

with tab_envs:
    st.subheader("Environments (Production/Unknown Blocked)")
    try:
        envs = client.get(f"/projects/{pid}/environments").get("data", [])
        builds = client.get(f"/projects/{pid}/builds").get("data", [])
    except ApiClientError as exc:
        st.error(exc.message)
        envs, builds = [], []
    if envs:
        st.dataframe(
            [{"Name": e["name"], "Kind": e["kind"], "Base URL": e["base_url"]} for e in envs],
            use_container_width=True,
        )
    with st.form("add_env_form"):
        e_name = st.text_input("Environment Name", placeholder="Local Demo")
        e_kind = st.selectbox("Kind", ["local", "dev", "qa", "staging"])
        e_url = st.text_input("Base URL (optional)", placeholder="http://127.0.0.1:9000")
        e_note = st.text_input("Authorization Note", placeholder="Synthetic local demo target")
        if st.form_submit_button("Add Environment"):
            try:
                client.post(
                    f"/projects/{pid}/environments",
                    json_body={
                        "name": e_name,
                        "kind": e_kind,
                        "base_url": e_url,
                        "authorization_note": e_note,
                    },
                )
                st.success("Environment saved.")
                st.rerun()
            except ApiClientError as exc:
                st.error(exc.message)
    if envs:
        st.subheader("Builds")
        if builds:
            st.dataframe(
                [
                    {"Label": b["label"], "Notes": b["change_notes"], "Env ID": b["environment_id"]}
                    for b in builds
                ],
                use_container_width=True,
            )
        with st.form("add_build_form"):
            env_map = {e["name"]: e["id"] for e in envs}
            b_env = st.selectbox("Environment", options=list(env_map.keys()))
            b_label = st.text_input("Build Label", placeholder="v1.0.0-qa1")
            b_notes = st.text_area("Change Notes")
            if st.form_submit_button("Add Build"):
                try:
                    client.post(
                        f"/projects/{pid}/builds",
                        json_body={
                            "environment_id": env_map[b_env],
                            "label": b_label,
                            "change_notes": b_notes,
                        },
                    )
                    st.success("Build recorded.")
                    st.rerun()
                except ApiClientError as exc:
                    st.error(exc.message)

with tab_danger:
    st.warning("Archiving preserves history and hides the project from the default selector.")
    if st.button("Archive Project"):
        try:
            client.patch(
                f"/projects/{pid}",
                json_body={"expected_version": active_project["version"], "archived": True},
            )
            st.session_state["active_project_id"] = None
            st.success("Project archived.")
            st.rerun()
        except ApiClientError as exc:
            st.error(exc.message)

    st.divider()
    st.error("Permanent delete removes all records scoped to this project.")
    if st.button("Preview Delete Scope & Token"):
        try:
            preview = client.get(f"/projects/{pid}/delete-preview").get("data", {})
            st.session_state["delete_preview"] = preview
        except ApiClientError as exc:
            st.error(exc.message)
    preview = st.session_state.get("delete_preview")
    if preview and preview.get("project_id") == pid:
        st.json(preview["impact_counts"])
        confirm = st.text_input("Enter confirmation token to permanently delete", value="")
        st.caption(f"Required token: `{preview['confirmation_token']}`")
        if st.button("Confirm Permanent Delete"):
            try:
                client.delete(f"/projects/{pid}", params={"confirmation_token": confirm.strip()})
                st.session_state["active_project_id"] = None
                st.session_state.pop("delete_preview", None)
                st.success("Project deleted.")
                st.rerun()
            except ApiClientError as exc:
                st.error(exc.message)
