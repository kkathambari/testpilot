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
    st.warning(
        "Add an authorized non-production environment (e.g. http://127.0.0.1:9001) in Project Settings first."
    )
    st.stop()

active_sess = next((s for s in sessions if s["state"] == "active"), None)
if active_sess is None:
    st.subheader("Start Isolated Browser Session")
    with st.form("start_browser_session_form"):
        env_map = {f"{e['name']} ({e['kind']} · {e['base_url']})": e["id"] for e in envs}
        picked_env = st.selectbox("Authorized Environment", options=list(env_map.keys()))
        c1, c2, c3 = st.columns(3)
        vw = c1.number_input("Viewport Width", min_value=320, max_value=2560, value=1440)
        vh = c2.number_input("Viewport Height", min_value=320, max_value=2560, value=900)
        launch_live = c3.checkbox("Launch Persistent Live Browser (Manual Login)", value=True)
        headless_mode = st.checkbox(
            "Run Headless (uncheck for visible window on desktop)", value=False
        )
        reuse_auth = st.checkbox(
            "Reuse saved staging login state (in-memory only, non-production)",
            value=False,
        )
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
                        "launch_live": launch_live,
                        "headless": headless_mode,
                        "reuse_auth_state": reuse_auth,
                    },
                    timeout=45.0,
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
    active_env_id = active_sess.get("environment_id")
    if active_env_id:
        try:
            auth_meta = client.get(
                f"/projects/{pid}/browser/environments/{active_env_id}/auth-state"
            ).get("data", {})
        except ApiClientError:
            auth_meta = {}
        st.caption(
            "Staging login state is stored strictly in RAM (never written to disk/DB/exports) "
            "for non-production environments only and clears automatically on restart or expiry."
        )
        ac1, ac2, ac3 = st.columns([2, 2, 1])
        if auth_meta.get("has_saved_state"):
            exp_hhmm = str(auth_meta.get("expires_at") or "")[11:16]
            ac1.info(
                f"Saved auth state: {auth_meta.get('cookie_count', 0)} cookie(s), "
                f"{auth_meta.get('origin_count', 0)} origin(s), expires at {exp_hhmm} UTC"
            )
        else:
            ac1.caption("No saved staging login state in memory for this environment.")
        if ac2.button("Save staging login state (in-memory only)"):
            try:
                saved = client.post(
                    f"/projects/{pid}/browser/sessions/{active_sess['id']}/auth-state/save"
                ).get("data", {})
                st.success(
                    f"Saved in memory: {saved.get('cookie_count', 0)} cookie(s), "
                    f"{saved.get('origin_count', 0)} origin(s)."
                )
                st.rerun()
            except ApiClientError as exc:
                st.error(exc.message)
        if auth_meta.get("has_saved_state") and ac3.button("Clear saved login state"):
            try:
                client.delete(f"/projects/{pid}/browser/environments/{active_env_id}/auth-state")
                st.info("Saved staging login state cleared from memory.")
                st.rerun()
            except ApiClientError as exc:
                st.error(exc.message)

    b1, b2, b3 = st.columns(3)
    if b1.button("Capture Current Live Page"):
        try:
            res = client.post(
                f"/projects/{pid}/browser/sessions/{active_sess['id']}/capture-current",
                timeout=45.0,
            ).get("data", {})
            st.session_state["last_capture"] = res
            st.success(f"Captured live page `{res['route']}` — Title: **{res['title']}**")
        except ApiClientError as exc:
            st.error(exc.message)
    if b2.button("Scan Text & UI on Live Page"):
        try:
            sres = client.post(
                f"/projects/{pid}/browser/sessions/{active_sess['id']}/scan-current",
                timeout=45.0,
            ).get("data", {})
            st.info(
                f"Live scan on `{sres['route']}`: {sres['text_findings_count']} text, "
                f"{sres['layout_findings_count']} layout candidate(s) logged."
            )
            if sres.get("findings_created"):
                st.dataframe(sres["findings_created"], use_container_width=True)
        except ApiClientError as exc:
            st.error(exc.message)
    if b3.button("Close Browser & Release RAM"):
        try:
            client.post(f"/projects/{pid}/browser/sessions/{active_sess['id']}/stop")
            st.info("Session stopped and Chromium closed.")
            st.rerun()
        except ApiClientError as exc:
            st.error(exc.message)

    st.divider()
    st.subheader("Auto-Explore & Test Site (Bounded, Read-Only)")
    st.caption(
        "Automatically saves your current login state in memory, closes the login browser window "
        "to free RAM (NFR-03 single-browser rule), follows in-scope navigation links "
        "(GET only — never clicks buttons or submits forms; logout/delete/download links skipped), "
        "runs text + UI/layout + console/network checks on every page, and logs candidate findings "
        "for your review."
    )
    with st.form("auto_crawl_form"):
        cr1, cr2 = st.columns([1, 2])
        crawl_max = cr1.slider("Max Pages to Visit", min_value=1, max_value=20, value=8)
        crawl_reuse = cr2.checkbox(
            "Reuse current logged-in staging session (in-memory only)", value=True
        )
        crawl_confirm = st.checkbox(
            "I confirm read-only GET crawling only inside the approved path scope (no form submissions or destructive actions)."
        )
        if st.form_submit_button("Start Auto-Explore & Test (Read-Only)"):
            try:
                cres = client.post(
                    f"/projects/{pid}/browser/crawl",
                    json_body={
                        "environment_id": active_sess["environment_id"],
                        "session_id": active_sess["id"],
                        "max_pages": int(crawl_max),
                        "viewport_width": int(active_sess["viewport"].split("x")[0]),
                        "viewport_height": int(active_sess["viewport"].split("x")[1]),
                        "reuse_auth_state": crawl_reuse,
                        "scope_confirmed": crawl_confirm,
                    },
                    timeout=180.0,
                ).get("data", {})
                st.session_state["last_crawl_result"] = cres
                st.rerun()
            except ApiClientError as exc:
                st.error(exc.message)

    with st.expander("Non-Submitting Field Check on Current Live Page"):
        with st.form("live_field_check_form"):
            fc1, fc2, fc3 = st.columns(3)
            l_sel = fc1.text_input("CSS Selector", value="#customer_name")
            l_name = fc2.text_input("Field Name", value="customer_name")
            l_type = fc3.selectbox("Input Type", options=["text", "textarea", "number", "email"])
            l_req = st.checkbox("Contract: required", value=False)
            if st.form_submit_button("Check Field Without Reloading"):
                try:
                    fres = client.post(
                        f"/projects/{pid}/browser/sessions/{active_sess['id']}/field-check",
                        json_body={
                            "field_selector": l_sel.strip(),
                            "field_name": l_name.strip(),
                            "input_type": l_type,
                            "required": True if l_req else None,
                        },
                        timeout=45.0,
                    ).get("data", {})
                    st.dataframe(fres.get("outcomes", []), use_container_width=True)
                except ApiClientError as exc:
                    st.error(exc.message)

    st.subheader("Capture Approved Page Checkpoint (Read-Only)")
    with st.form("capture_form"):
        target_url = st.text_input(
            "Approved URL",
            value=f"{active_sess['scope_origin']}/orders/sample",
        )
        cp_reuse = st.checkbox("Reuse saved staging login state (in-memory only)", value=False)
        if st.form_submit_button("Capture Page Snapshot"):
            try:
                res = client.post(
                    f"/projects/{pid}/browser/sessions/{active_sess['id']}/capture",
                    json_body={
                        "url": target_url.strip(),
                        "headless": True,
                        "reuse_auth_state": cp_reuse,
                    },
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
            st.image(
                img_bytes,
                caption=f"{cap_data['route']} ({cap_data['viewport']})",
                use_container_width=True,
            )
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

last_crawl = st.session_state.get("last_crawl_result")
if last_crawl:
    st.divider()
    st.subheader("Last Auto-Explore & Test Report")
    st.success(
        f"Auto-explored {last_crawl.get('pages_visited', 0)} page(s) — "
        f"**{last_crawl.get('total_findings_created', 0)}** new candidate finding(s), "
        f"{last_crawl.get('total_findings_deduplicated', 0)} deduplicated "
        f"(stopped: `{last_crawl.get('stopped_reason')}`)."
    )
    cm1, cm2, cm3, cm4 = st.columns(4)
    cm1.metric("Pages Visited", last_crawl.get("pages_visited", 0))
    cm2.metric("New Findings", last_crawl.get("total_findings_created", 0))
    cm3.metric("Links Skipped", last_crawl.get("skipped_links_count", 0))
    cm4.metric("Stopped Reason", str(last_crawl.get("stopped_reason", "—")))
    if last_crawl.get("pages"):
        st.dataframe(
            [
                {
                    "Route": p["route"],
                    "HTTP": p.get("status_code"),
                    "Title": p.get("title", ""),
                    "Text": p.get("text_findings", 0),
                    "Layout": p.get("layout_findings", 0),
                    "Errors": p.get("error_events", 0),
                    "New Findings": p.get("findings_created", 0),
                }
                for p in last_crawl["pages"]
            ],
            use_container_width=True,
        )
    st.page_link("pages/10_Findings.py", label="Review Candidate Findings →")
    if last_crawl.get("skipped_links"):
        with st.expander("Skipped Links (Safety Denylist / Out of Scope)"):
            st.dataframe(last_crawl["skipped_links"], use_container_width=True)
