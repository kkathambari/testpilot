"""Read-only project-scoped Testing Mentor chat (FR-108)."""

from __future__ import annotations

import streamlit as st
from ui.api_client import ApiClientError, get_client, render_sidebar_project_selector, status_badge

st.set_page_config(page_title="Agent Chat — TestPilot AI", layout="wide")
client = get_client()
active_project = render_sidebar_project_selector(client)
st.title("Testing Mentor Chat (Read-Only)")
st.caption(
    "Project-scoped QA mentor. References saved IDs (REQ-###, TC-###, BUG-###) when relevant. "
    "Cannot execute tests, run code, approve plans, or alter records."
)

if active_project is None:
    st.info("Create or select a project first in Project Settings.")
    st.stop()

pid = active_project["id"]
try:
    chats = client.get(f"/projects/{pid}/chats").get("data", [])
except ApiClientError as exc:
    st.error(exc.message)
    chats = []

if not chats:
    if st.button("Start Mentor Chat Session"):
        try:
            created = client.post(
                f"/projects/{pid}/chats", json_body={"title": "Testing Mentor"}
            ).get("data", {})
            st.session_state["active_chat_id"] = created["id"]
            st.rerun()
        except ApiClientError as exc:
            st.error(exc.message)
    st.stop()

chat_map = {f"{c['title']} ({c['id'][:8]})": c["id"] for c in chats}
selected_label = st.selectbox("Session", options=list(chat_map.keys()))
session_id = chat_map[selected_label]

try:
    messages = client.get(f"/projects/{pid}/chats/{session_id}/messages").get("data", [])
except ApiClientError as exc:
    st.error(exc.message)
    messages = []

for msg in messages:
    with st.chat_message(msg["role"]):
        st.write(msg["content"])
        if msg.get("source_refs"):
            st.caption("Sources: " + ", ".join(msg["source_refs"]))
        if msg.get("assumptions"):
            st.caption("Assumptions: " + "; ".join(msg["assumptions"]))

last_chat_job = st.session_state.get("last_chat_job")
if last_chat_job:
    try:
        job = client.get(f"/jobs/{last_chat_job}").get("data", {})
        if job["state"] in {"queued", "running"}:
            st.info(f"Mentor thinking... {status_badge(job['state'])}")
            if st.button("Check Response"):
                st.rerun()
        elif job["state"] == "failed":
            st.error(job.get("error_message") or "Mentor request failed.")
    except ApiClientError:
        pass

question = st.chat_input("Ask a testing or coverage question about this project...")
if question:
    try:
        res = client.post(
            f"/projects/{pid}/chats/{session_id}/messages",
            json_body={"question": question},
        ).get("data", {})
        st.session_state["last_chat_job"] = res["job_id"]
        st.rerun()
    except ApiClientError as exc:
        st.error(exc.message)
