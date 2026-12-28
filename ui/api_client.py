"""HTTP client wrapper connecting Streamlit UI to the local TestPilot FastAPI service."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

import httpx
import streamlit as st


class ApiClientError(Exception):
    """Safe user-facing API error (never exposes stack traces or tokens)."""

    def __init__(self, message: str, *, code: str = "api_error", status_code: int = 0) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


def _load_api_base() -> str:
    host = os.environ.get("APP_HOST", "127.0.0.1")
    port = os.environ.get("API_PORT", "8000")
    return f"http://{host}:{port}/api/v1"


def _load_token() -> str:
    env_tok = os.environ.get("APP_TOKEN", "").strip()
    if env_tok:
        return env_tok
    data_dir = Path(os.environ.get("DATA_DIR", "data"))
    token_path = data_dir / ".app_token"
    if token_path.exists():
        return token_path.read_text(encoding="utf-8").strip()
    return ""


class TestPilotClient:
    def __init__(self, base_url: str | None = None, token: str | None = None) -> None:
        self.base_url = (base_url or _load_api_base()).rstrip("/")
        self.token = token if token is not None else _load_token()

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if extra:
            headers.update(extra)
        return headers

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        try:
            with httpx.Client(timeout=timeout, trust_env=False) as client:
                resp = client.request(
                    method,
                    url,
                    headers=self._headers(),
                    json=json_body,
                    params=params,
                    files=files,
                )
        except httpx.HTTPError as exc:
            raise ApiClientError(
                f"Cannot reach local TestPilot API at {self.base_url}. Ensure the API service is running.",
                code="api_unreachable",
            ) from exc

        if resp.status_code >= 400:
            try:
                err_payload = resp.json().get("error", {})
                msg = str(err_payload.get("message") or f"Request failed ({resp.status_code}).")
                code = str(err_payload.get("code") or "api_error")
            except ValueError:
                msg = f"Request failed with status {resp.status_code}."
                code = "api_error"
            raise ApiClientError(msg, code=code, status_code=resp.status_code)

        return resp.json()  # type: ignore[no-any-return]

    def download(self, path: str) -> bytes:
        url = f"{self.base_url}{path}"
        try:
            with httpx.Client(timeout=30.0, trust_env=False) as client:
                resp = client.get(url, headers=self._headers())
        except httpx.HTTPError as exc:
            raise ApiClientError("Cannot download file from local API.") from exc
        if resp.status_code >= 400:
            raise ApiClientError(f"Download failed (HTTP {resp.status_code}).")
        return resp.content

    def get(self, path: str, *, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._request("GET", path, params=params)

    def post(
        self,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        return self._request(
            "POST", path, json_body=json_body, params=params, files=files, timeout=timeout
        )

    def patch(self, path: str, *, json_body: dict[str, Any]) -> dict[str, Any]:
        return self._request("PATCH", path, json_body=json_body)

    def delete(self, path: str, *, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._request("DELETE", path, params=params)

    def wait_for_job(
        self, job_id: str, *, max_wait_s: float = 200.0, poll_s: float = 1.5
    ) -> dict[str, Any]:
        deadline = time.monotonic() + max_wait_s
        while time.monotonic() < deadline:
            data = self.get(f"/jobs/{job_id}").get("data", {})
            state = data.get("state")
            if state in {"succeeded", "failed", "canceled", "interrupted"}:
                return data
            time.sleep(poll_s)
        return self.get(f"/jobs/{job_id}").get("data", {})


def get_client() -> TestPilotClient:
    return TestPilotClient()


def render_sidebar_project_selector(client: TestPilotClient) -> dict[str, Any] | None:
    """Shared sidebar showing active project, phase badge, and Ollama connectivity."""
    st.sidebar.title("TestPilot AI")
    st.sidebar.caption("Local-first QA workstation · SRS v2.0")
    try:
        projects = client.get("/projects").get("data", [])
    except ApiClientError as exc:
        st.sidebar.error(exc.message)
        return None

    if not projects:
        st.sidebar.info("No projects yet. Create your first project in Project Settings.")
        st.session_state["active_project_id"] = None
        return None

    labels = {f"{p['key']} — {p['name']}": p for p in projects}
    keys = list(labels.keys())
    current_id = st.session_state.get("active_project_id")
    default_idx = 0
    for idx, proj in enumerate(labels.values()):
        if proj["id"] == current_id:
            default_idx = idx
            break

    selected_label = st.sidebar.selectbox("Active Project", options=keys, index=default_idx)
    active = labels[selected_label]
    st.session_state["active_project_id"] = active["id"]
    st.sidebar.divider()
    try:
        health = client.get("/health").get("data", {})
        ollama = health.get("ollama", {})
        provider_name = str(ollama.get("provider") or "unknown").lower()
        model_name = ollama.get("model") or ""
        if provider_name == "mock":
            st.sidebar.warning(
                f"AI: MOCK MODE ({model_name}) — synthetic responses only, NOT live Ollama."
            )
            st.warning(
                "**MOCK AI MODE ACTIVE** — Responses on this page are deterministic synthetic "
                "fixtures for testing and do **not** come from a live Ollama model. Set "
                "`AI_PROVIDER=ollama` in `.env` for real local AI inference."
            )
        elif provider_name == "disabled":
            st.sidebar.info("AI: Disabled (manual QA mode)")
        elif ollama.get("reachable") and ollama.get("model_installed"):
            st.sidebar.warning(
                f"AI: Ollama [EXPERIMENTAL] ({model_name}) — CPU-only requests may time out; "
                "all AI drafts require human review."
            )
        elif ollama.get("reachable"):
            st.sidebar.warning(f"AI: Ollama connected, model missing ({model_name})")
        else:
            st.sidebar.error("AI: Ollama offline (manual mode works)")
        caps = health.get("capabilities", {})
        enabled_labels = [
            name
            for flag, name in (
                ("phase_2_browser", "Browser"),
                ("phase_3_ui_checks", "UI/Text"),
                ("phase_4_api_lab", "API Lab"),
                ("phase_5_reporting", "Reports"),
                ("phase_6_agent", "Agent"),
            )
            if caps.get(flag)
        ]
        if enabled_labels:
            st.sidebar.caption("Enabled modules: " + ", ".join(enabled_labels))
        else:
            st.sidebar.caption(
                "Phases 2–6 modules are currently disabled (set ENABLE_*=true in .env)."
            )
    except ApiClientError:
        st.sidebar.warning("Health status unavailable")
    _render_grouped_sidebar_nav()
    return active


def _render_grouped_sidebar_nav() -> None:
    """Grouped navigation preserving all 15 pages + Home without duplicate flat listings."""
    st.sidebar.divider()
    st.sidebar.page_link("Home.py", label="Dashboard")
    with st.sidebar.expander("Setup & Design", expanded=True):
        st.page_link("pages/1_Project_Settings.py", label="1. Project Settings")
        st.page_link("pages/2_Requirements.py", label="2. Requirements")
        st.page_link("pages/3_Test_Design.py", label="3. Test Design")
        st.page_link("pages/4_Test_Cases.py", label="4. Test Cases")
        st.page_link("pages/5_Bugs.py", label="5. Bugs")
    with st.sidebar.expander("Execution & Inspection", expanded=True):
        st.page_link("pages/8_Website_Inspector.py", label="8. Website Inspector")
        st.page_link("pages/9_Workflows.py", label="9. Workflows")
        st.page_link("pages/10_Findings.py", label="10. Findings")
        st.page_link("pages/11_UI_Text_Checks.py", label="11. UI & Text Checks")
        st.page_link("pages/12_Input_Validation.py", label="12. Input Validation")
    with st.sidebar.expander("API & Reporting", expanded=False):
        st.page_link("pages/13_API_Lab.py", label="13. API Lab")
        st.page_link("pages/14_Reports_and_Workspace.py", label="14. Reports & Workspace")
    with st.sidebar.expander("Supervised Agent & System", expanded=False):
        st.page_link("pages/6_Agent_Chat.py", label="6. Agent Chat")
        st.page_link("pages/15_Agent_Workspace.py", label="15. Agent Workspace")
        st.page_link("pages/7_Settings_Health.py", label="7. Settings & Health")


def status_badge(text: str) -> str:
    """Consistent accessible text label alongside status."""
    mapping = {
        "approved": "[APPROVED]",
        "draft": "[DRAFT]",
        "archived": "[ARCHIVED]",
        "discarded": "[DISCARDED]",
        "succeeded": "[SUCCEEDED]",
        "failed": "[FAILED]",
        "queued": "[QUEUED]",
        "running": "[RUNNING]",
        "canceled": "[CANCELED]",
        "interrupted": "[INTERRUPTED]",
    }
    return mapping.get(text.lower(), f"[{text.upper()}]")
