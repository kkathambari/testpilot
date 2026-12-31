"""TestPilot AI — Home / Dashboard (SRS Section 2.2, FR-110)."""

from __future__ import annotations

import streamlit as st

from ui.api_client import ApiClientError, get_client, render_sidebar_project_selector, status_badge

st.set_page_config(page_title="TestPilot AI — Dashboard", page_icon="🧪", layout="wide")

client = get_client()
active_project = render_sidebar_project_selector(client)

st.title("TestPilot AI — QA Dashboard")
st.caption(
    "Local-first manual & deterministic QA workstation. AI drafts always require human review "
    "before approval and never count as executed tests or confirmed defects."
)

# Live environment & AI provider health banner (text + status labels, never color alone)
health_data: dict = {}
try:
    health_data = client.get("/health").get("data", {})
except ApiClientError:
    health_data = {}

caps = health_data.get("capabilities", {}) if isinstance(health_data, dict) else {}
ai_info = health_data.get("ollama", {}) if isinstance(health_data, dict) else {}
mem_info = health_data.get("memory", {}) if isinstance(health_data, dict) else {}
provider_name = str(ai_info.get("provider") or caps.get("ai_provider") or "disabled")

if provider_name == "disabled":
    ai_label = "AI: DISABLED (100% offline deterministic QA)"
elif provider_name == "mock":
    ai_label = "AI: MOCK (development/test only — not live AI)"
else:
    ai_label = f"AI: OLLAMA / {ai_info.get('model', 'unknown')} (EXPERIMENTAL — review every draft)"

mem_status = str(mem_info.get("status") or "unknown").upper()
mem_used_pct = mem_info.get("used_pct", "?")
b1, b2, b3 = st.columns(3)
b1.info(f"**{ai_label}**")
if mem_status == "SHUTDOWN":
    b2.error(f"**RAM Status: {mem_status}** ({mem_used_pct}% host used — scans blocked)")
elif mem_status in {"WARNING", "SUSPEND"}:
    b2.warning(f"**RAM Status: {mem_status}** ({mem_used_pct}% host used)")
else:
    b2.info(f"**RAM Status: {mem_status}** ({mem_used_pct}% host used)")
b3.info("**Safety Rails:** Loopback only · Prod blocked · Telemetry OFF")

if active_project is None:
    st.warning(
        "Welcome! Follow the guided setup below to create your first project and authorized "
        "non-production environment."
    )
    st.markdown(
        """
1. Open **1. Project Settings** and create a project with explicit scope acknowledgement.
2. Register an authorized non-production environment (e.g., `http://127.0.0.1:9001` demo site).
3. Add requirements or launch **8. Website Inspector** for deterministic read-only checks.
4. Review findings, draft bugs, export CSV/XLSX reports, and retest fixes.
        """
    )
    st.page_link("pages/1_Project_Settings.py", label="Open Project Settings →", icon="📁")
    st.stop()

st.subheader(f"Active project: {active_project['key']} — {active_project['name']}")
if active_project.get("description"):
    st.write(active_project["description"])

try:
    metrics = client.get(f"/projects/{active_project['id']}/metrics").get("data", {})
except ApiClientError as exc:
    st.error(exc.message)
    st.stop()

counts = metrics.get("counts", {})
c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("Sources", counts.get("sources", 0))
c2.metric("Requirements", counts.get("requirements", 0))
c3.metric("Cases (Approved)", counts.get("test_cases_approved", 0))
c4.metric("Cases (Draft)", counts.get("test_cases_draft", 0))
c5.metric("Bugs (Total)", counts.get("bugs_total", 0))

if caps.get("phase_5_reporting"):
    try:
        ws = client.get(f"/projects/{active_project['id']}/workspace/dashboard").get("data", {})
        fc = ws.get("findings_by_status", {}) if isinstance(ws, dict) else {}
        rc = ws.get("outcome_counts", {}) if isinstance(ws, dict) else {}
        cov = ws.get("requirement_coverage_pct")
        d1, d2, d3, d4, d5 = st.columns(5)
        d1.metric("Req Coverage", f"{cov}%" if cov is not None else "N/A")
        d2.metric("PASS", rc.get("pass", 0))
        d3.metric("FAIL", rc.get("fail", 0))
        d4.metric("BLOCKED", rc.get("blocked", 0))
        d5.metric(
            "Findings (New / Conf.)",
            f"{fc.get('NEW', 0)} / {fc.get('CONFIRMED', 0)}",
        )
    except ApiClientError:
        pass

with st.expander("Guided 13-Step QA Workflow Checklist"):
    st.markdown(
        """
1. **Create project** (Project Settings)
2. **Register authorized environment** (non-production origin/path allowlist)
3. **Add requirements** (Requirements — paste/upload UTF-8, MD, PDF, DOCX)
4. **Generate test cases** (Test Design — deterministic EP/BVA or optional experimental AI)
5. **Review & approve cases** (Test Cases — explicit human approval gate)
6. **Execute approved tests** (Workflows / Website Inspector / API Lab)
7. **Inspect results** (separate `PASS`, `FAIL`, `BLOCKED`, `ERROR`, `OBSERVED`, `INCONCLUSIVE`)
8. **Collect sanitized evidence** (masked screenshots, redacted headers/logs)
9. **Create candidate bug reports** (Findings → Draft Bug)
10. **Review & confirm defects** (Bugs — human decision required)
11. **Export reports** (Reports & Workspace — redacted, formula-safe CSV/XLSX)
12. **Re-run tests after a fix** (fresh single-use approval)
13. **Track regression outcomes** (Agent Workspace / Runs comparison)
        """
    )

st.divider()
col_left, col_right = st.columns(2)

with col_left:
    st.markdown("### Recent Activity")
    events = metrics.get("recent_activity", [])
    if not events:
        st.caption("No activity recorded yet in this project.")
    else:
        for ev in events[:10]:
            st.write(
                f"- **{ev['event_type']}** ({ev.get('object_type', '')}) — `{ev['created_at'][:19]}Z`"
            )

with col_right:
    st.markdown("### Recent AI Jobs")
    jobs = metrics.get("recent_jobs", [])
    if not jobs:
        st.caption("No background jobs yet.")
    else:
        for job in jobs[:10]:
            st.write(
                f"- {status_badge(job['state'])} **{job['kind']}** — "
                f"{job.get('progress_message', '')} ({job.get('progress', 0)}%)"
            )
            if job.get("error_message"):
                st.caption(f"  Error: {job['error_message']}")

st.divider()
st.markdown("### Quick Actions")
qa1, qa2, qa3, qa4 = st.columns(4)
qa1.page_link("pages/2_Requirements.py", label="Upload / Analyze Requirements")
qa2.page_link("pages/3_Test_Design.py", label="Generate Test Cases")
qa3.page_link("pages/4_Test_Cases.py", label="Review & Export Cases")
qa4.page_link("pages/5_Bugs.py", label="Draft Bug Report")

try:
    caps = client.get("/health").get("data", {}).get("capabilities", {})
except ApiClientError:
    caps = {}

extra_links: list[tuple[str, str]] = []
if caps.get("phase_2_browser"):
    extra_links.append(("pages/8_Website_Inspector.py", "Website Inspector"))
if caps.get("phase_3_ui_checks"):
    extra_links.append(("pages/11_UI_Text_Checks.py", "UI & Text Checks"))
if caps.get("phase_4_api_lab"):
    extra_links.append(("pages/13_API_Lab.py", "API Lab"))
if caps.get("phase_5_reporting"):
    extra_links.append(("pages/14_Reports_and_Workspace.py", "Reports & Workspace"))
if caps.get("phase_6_agent"):
    extra_links.append(("pages/15_Agent_Workspace.py", "Agent Workspace"))
if extra_links:
    st.markdown("### Active Testing Modules")
    cols = st.columns(len(extra_links))
    for col, (page_path, label) in zip(cols, extra_links, strict=False):
        col.page_link(page_path, label=label)
