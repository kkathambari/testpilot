"""Website Inspector — Authorized Browser Sessions & Read-Only DOM Capture (SRS v2.0 P2-01..P2-04)."""

from __future__ import annotations

import streamlit as st
from ui.api_client import ApiClientError, get_client, render_sidebar_project_selector

st.set_page_config(page_title="Website Inspector — TestPilot AI", layout="wide")
client = get_client()
active_project = render_sidebar_project_selector(client)
st.title("Website Inspector (Deterministic — No AI Required)")

try:
    cap = client.get("/browser/capability").get("data", {})
except ApiClientError as exc:
    st.error(exc.message)
    st.stop()

if not cap.get("enabled"):
    st.warning(
        "Phase 2 Website Testing Engine is disabled. Set `ENABLE_BROWSER=true` in `.env` "
        "and restart the API to enable authorized browser sessions."
    )
    st.caption(f"Playwright status: {cap.get('message', '')}")
    st.stop()

if active_project is None:
    st.info("Create or select a project first in Project Settings.")
    st.stop()

pid = active_project["id"]
try:
    envs = client.get(f"/projects/{pid}/environments").get("data", [])
    sessions = client.get(f"/projects/{pid}/browser/sessions").get("data", [])
except ApiClientError as exc:
    st.error(exc.message)
    st.stop()

if not envs:
    st.warning("Add an authorized non-production environment (e.g. http://127.0.0.1:9001) in Project Settings first.")
    st.stop()

active_sess = next((s for s in sessions if s["state"] == "active"), None)
if active_sess is None:
    st.subheader("Start Isolated Browser Session")
    with st.form("start_browser_session_form"):
        env_map = {f"{e['name']} ({e['kind']} · {e['base_url']})": e["id"] for e in envs}
        picked_env = st.selectbox("Authorized Environment", options=list(env_map.keys()))
        c1, c2 = st.columns(2)
        vw = c1.number_input("Viewport Width", min_value=320, max_value=2560, value=1440)
        vh = c2.number_input("Viewport Height", min_value=320, max_value=2560, value=900)
        note = st.text_input("Approval Note", placeholder="Authorized synthetic localhost fixture")
        confirmed = st.checkbox(
            "I confirm this target origin is authorized non-production scope and no personal cookies/profiles will be used."
        )
        if st.form_submit_button("Start Session"):
            try:
                client.post(
                    f"/projects/{pid}/browser/sessions",
                    json_body={
                        "environment_id": env_map[picked_env],
                        "viewport_width": int(vw),
                        "viewport_height": int(vh),
                        "scope_confirmed": confirmed,
                        "approval_note": note,
                    },
                )
                st.success("Isolated browser session started.")
                st.rerun()
            except ApiClientError as exc:
                st.error(exc.message)
else:
    st.success(
        f"Active Session `{active_sess['id'][:8]}` — Scope: `{active_sess['scope_origin']}` "
        f"· Viewport: `{active_sess['viewport']}`"
    )
    if st.button("Stop Active Session"):
        try:
            client.post(f"/projects/{pid}/browser/sessions/{active_sess['id']}/stop")
            st.info("Session stopped.")
            st.rerun()
        except ApiClientError as exc:
            st.error(exc.message)

    st.subheader("Capture Approved Page Checkpoint (Read-Only)")
    with st.form("capture_form"):
        target_url = st.text_input(
            "Approved URL",
            value=f"{active_sess['scope_origin']}/orders/sample",
        )
        if st.form_submit_button("Capture Page Snapshot"):
            try:
                res = client.post(
                    f"/projects/{pid}/browser/sessions/{active_sess['id']}/capture",
                    json_body={"url": target_url.strip(), "headless": True},
                    timeout=60.0,
                ).get("data", {})
                st.session_state["last_capture"] = res
                st.success(f"Captured `{res['route']}` — Title: **{res['title']}**")
            except ApiClientError as exc:
                st.error(exc.message)

    cap_data = st.session_state.get("last_capture")
    if cap_data:
        inv = cap_data.get("inventory", {})
        counts = inv.get("counts", {})
        m1, m2, m3, m4, m5 = st.columns(5)
        m1.metric("Headings", counts.get("headings", 0))
        m2.metric("Inputs", counts.get("inputs", 0))
        m3.metric("Buttons", counts.get("buttons", 0))
        m4.metric("Links", counts.get("links", 0))
        m5.metric("Broken Images", counts.get("broken_images", 0))

        try:
            img_bytes = client.download(f"/projects/{pid}/evidence/{cap_data['screenshot_key']}")
            st.image(img_bytes, caption=f"{cap_data['route']} ({cap_data['viewport']})", use_container_width=True)
        except ApiClientError:
            st.caption("Screenshot preview unavailable.")

        if cap_data.get("events"):
            st.warning("Observed Console / Network / Scope Events:")
            st.dataframe(cap_data["events"], use_container_width=True)
        if cap_data.get("findings_created"):
            st.info("Candidate Findings Logged (see Findings page to review):")
            st.dataframe(cap_data["findings_created"], use_container_width=True)
        with st.expander("Structured DOM Inventory (Read-Only Metadata)"):
            st.json(inv)
