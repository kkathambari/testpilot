"""Settings, Ollama connection test, health diagnostics, and capability flags (FR-110)."""

from __future__ import annotations

import streamlit as st
from ui.api_client import ApiClientError, get_client, render_sidebar_project_selector

st.set_page_config(page_title="Settings & Health — TestPilot AI", layout="wide")
client = get_client()
render_sidebar_project_selector(client)
st.title("Settings & Health Diagnostics")

if st.button("Re-check Health & Ollama Connection"):
    st.rerun()

try:
    health = client.get("/health").get("data", {})
    prefs = client.get("/settings").get("data", {})
except ApiClientError as exc:
    st.error(exc.message)
    st.stop()

c1, c2, c3, c4 = st.columns(4)
c1.metric("API Status", health.get("api_status", "unknown").upper())
c2.metric("DB Integrity", "OK" if health.get("db_integrity_ok") else "FAIL")
c3.metric("DB Migration", str(health.get("db_migration", "—")))
c4.metric("Free Disk", f"{health.get('disk_free_gb', 0)} GB")

st.divider()
ollama = health.get("ollama", {})
provider_name = str(ollama.get("provider") or "unknown").lower()
st.subheader("Local AI Provider Status")
if provider_name == "mock":
    st.warning(
        "MOCK MODE ACTIVE — Synthetic deterministic responses only. "
        "This is NOT real Ollama AI inference."
    )
elif provider_name == "disabled":
    st.info("AI provider is disabled. Manual QA workflows and exports remain active.")
elif ollama.get("reachable") and ollama.get("model_installed"):
    st.success(f"Live Ollama Connected — {ollama.get('message')}")
elif ollama.get("reachable"):
    st.warning(ollama.get("message"))
else:
    st.error(ollama.get("message"))

mode_label = (
    "LIVE OLLAMA"
    if provider_name == "ollama"
    else ("MOCK (SYNTHETIC)" if provider_name == "mock" else "DISABLED")
)
st.write(
    f"**Mode:** `{mode_label}` · **Provider:** `{provider_name}` · "
    f"**URL:** `{prefs.get('ollama_url')}` · **Model:** `{ollama.get('model')}`"
)
if ollama.get("model_digest"):
    st.caption(f"Model Digest: `{ollama.get('model_digest')}`")
installed = ollama.get("installed_models", [])
if installed:
    st.write("**Installed Local Models:** " + ", ".join(f"`{m}`" for m in installed))

with st.form("prefs_form"):
    model_options = (
        installed if installed else [prefs.get("ollama_model", "qwen3:4b-instruct-2507-q4_K_M")]
    )
    current_model = prefs.get("ollama_model", model_options[0])
    if current_model not in model_options:
        model_options = [current_model, *model_options]
    new_model = st.selectbox(
        "Active Model", options=model_options, index=model_options.index(current_model)
    )
    new_batch = st.slider(
        "Default Cases per Batch",
        min_value=1,
        max_value=10,
        value=int(prefs.get("ai_case_batch", 5)),
    )
    new_tz = st.text_input(
        "Display Timezone (IANA)", value=prefs.get("app_timezone", "Asia/Kolkata")
    )
    if st.form_submit_button("Save Preferences"):
        try:
            client.patch(
                "/settings",
                json_body={
                    "ollama_model": new_model,
                    "ai_case_batch": new_batch,
                    "app_timezone": new_tz,
                },
            )
            st.success("Preferences updated.")
            st.rerun()
        except ApiClientError as exc:
            st.error(exc.message)

st.divider()
st.subheader("Capability Flags & Release Status (SRS v2.0)")
caps = health.get("capabilities", {})
st.warning(
    f"AI Test Generation Status: **{str(caps.get('ai_generation_status', 'experimental')).upper()}** "
    f"· Prompt Version: `{caps.get('prompt_version', '—')}` "
    f"· NFR-07 Gate: `{caps.get('nfr_07_ai_quality_gate', 'unmet_experimental')}`"
)
st.json(caps)
st.caption(
    "Telemetry and production target execution are hard-disabled in the baseline. "
    "Phase 2 (Website Inspector/Playwright), Phase 3 (UI/Text/Input Checks), Phase 4 (API Lab), "
    "Phase 5 (Findings/Reports/Backup), and Phase 6 (Supervised Agent) remain disabled until "
    "their phase gates are implemented and approved."
)
