# TestPilot AI — Architecture & Traceability (Foundation + Phase 1)

## Runtime Boundaries
```
Streamlit UI (127.0.0.1:8501)
   └─ Bearer token HTTP (no direct DB access) ──► FastAPI API (127.0.0.1:8000)
                                                    ├─ Auth / Request ID / Safe errors
                                                    ├─ Policy / Redaction / Scope checks
                                                    ├─ Domain Services (ACID SQLite)
                                                    └─ Durable Job Queue (jobs table)
                                                          ▲
Single Job Worker (python -m app.jobs.worker) ────────────┘
   └─ AI Orchestrator (redaction + delimiters + strict Pydantic + 1 repair retry)
         └─ OllamaProvider (_simplify_schema_for_ollama) ──► Local Ollama (127.0.0.1:11434)
```

## Key Phase 1 & Phase 1B Stabilization Fixes
1. **Strict Phase 1B `GeneratedCaseDraft` schema (`app/ai/schemas.py`)**: Removed silent defaults on `type`, `priority`, `requirement_refs`, `assumptions`, `unanswered_questions`; added `is_exploratory`, `requirement_revision`, `test_objective`, `test_technique`, `input_data`, `confirmed_facts`, and traceability validator.
2. **Post-generation contradiction detection (`app/ai/consistency.py`)**: Flags `BLOCKED` / `NEEDS_REQUIREMENT_CLARIFICATION` with conflicting requirement & generated expected text without auto-discarding drafts; surfaced in `ui/pages/3_Test_Design.py` and persisted in `provenance_json`.
3. **Polarity- & boundary-aware duplicate detection (`app/services/cases.py`)**: Weighted multi-field scoring with hard polarity and disjoint-boundary vetoes (`100%` precision, `100%` recall on labeled benchmark).
4. **Mock vs. Live AI UI clarity (`ui/api_client.py`, `ui/pages/7_Settings_Health.py`)**: Fixed sidebar/health display so `AI_PROVIDER=mock` shows explicit `MOCK MODE` warnings instead of `AI: Ready`.
5. **Ollama `0.20.4` HTTP 500 JSON Schema compatibility (`app/ai/provider.py`)**: Added `_simplify_schema_for_ollama()` preserving real field names inside `properties` (e.g. `"title"`).
6. **Accurate HTTP error classification (`app/ai/provider.py`)**: Caught `httpx.HTTPStatusError` separately before `httpx.HTTPError` so non-200 Ollama responses report their actual HTTP status code.
7. **SQLAlchemy double-join bug (`app/services/cases.py`, `app/services/exports.py`)**: Added `.select_from(CaseRequirement)` to avoid ambiguous `requirements` join.
8. **Streamlit privacy/headless config (`.streamlit/config.toml`, `scripts/start.ps1`)** and **Alembic `path_separator = os`**.

## Requirement Traceability (Phase 1)
| Requirement | Implementation | Verification |
|---|---|---|
| FR-101 Projects/Modules | `app/services/projects.py`, `ui/pages/1_Project_Settings.py` | `test_at01_project_isolation_and_lifecycle`, `test_settings_modules_envs_builds_and_projects_routes` |
| FR-102 Source Extraction | `app/evidence/extractors.py`, `app/services/sources_reqs.py` | `tests/unit/test_extractors.py`, `test_extractors_edge_cases` |
| FR-103 Req Analysis | `app/services/ai_tasks.py`, `ui/pages/2_Requirements.py` | `test_at02_and_at03_end_to_end_phase1_flow` |
| FR-104 Case Generation | `app/services/ai_tasks.py`, `ui/pages/3_Test_Design.py` | `test_five_flow_functional_acceptance` (mock), `test_live_ollama_health_and_structured_generation` (live) |
| FR-105 Review / Duplicates | `app/services/cases.py` | `test_five_flow_functional_acceptance`, `test_sources_reqs_cases_bugs_chats_and_exports_routes` |
| FR-106 Bug Drafting | `app/services/bugs.py`, `app/services/ai_tasks.py` | `test_five_flow_functional_acceptance`, `test_at02_and_at03_end_to_end_phase1_flow` |
| FR-107 CSV/XLSX Export | `app/services/exports.py`, `app/policy/redaction.py` | `test_sanitize_spreadsheet_cell_prefixes_formulas`, `test_five_flow_functional_acceptance` |
| FR-108 Mentor Chat | `app/services/ai_tasks.py`, `ui/pages/6_Agent_Chat.py` | `test_at02_and_at03_end_to_end_phase1_flow`, live `OllamaProvider` check |
| FR-109 Persistence / Fallback | `app/db/`, `app/jobs/queue.py`, `app/ai/provider.py` | `test_recover_interrupted_jobs`, `test_job_queue_idempotency_claim_and_cancel`, `test_worker_execute_job_error_and_cancel_paths` |
| FR-110 Dashboard / Health | `app/api/routes.py`, `ui/Home.py`, `ui/pages/7_Settings_Health.py` | `test_auth_and_health_endpoints`, live `/api/v1/health` probe (`547 ms`) |

## Security & NFR Gates
- **NFR-01 Privacy**: Local-only inference/storage, `ENABLE_TELEMETRY=false`, Streamlit `gatherUsageStats = false`.
- **NFR-02 Access**: Loopback enforcement, constant-time bearer token check, cross-project `404` isolation.
- **NFR-03 Resource**: Runtime RAM measured at `3.26 GiB` (`num_ctx=4096`) / `2.97 GiB` (`num_ctx=2048`) with `size_vram: 0`; `MAX_ACTIVE_JOBS=1` prevents concurrent CPU contention.
- **NFR-05 Reliability**: Live CPU-only inference (~`1.0 tok/s`) exceeds `120 s` target for full 10-case batches; documented mitigation in `README.md`.
- **NFR-06 Integrity**: WAL + `foreign_keys=ON`, Alembic round-trip test, optimistic concurrency (`409`), restart persistence verified.
- **NFR-08 Security**: Redaction, delimiter escaping, path traversal denial, formula injection escaping, production/unknown environment denial, upload magic-byte & zip-bomb guards.

## Deferred to Later Phases (Schema Ready, Endpoints Gated)
- **Phase 2**: CSV/XLSX import, suites/runs/step execution, attachments, full coverage/metrics, daily/weekly reports, full backup/restore UI.
- **Phase 3**: Declarative web/API DSL editor, approval hashes & OS keyring secrets, Playwright Chromium & API runners, regression comparison.
- **Phase 4**: DOM discovery, visual diff/optional vision, supervised exploration, Appium Android adapter, FTS5/scoped retrieval.

## P0 + P1 Functional Testing Upgrade (Current Head: `c7a1f3e9b210`)
- **ActionPlan v2 (`app/runners/contracts.py`, `app/runners/browser.py`)**: Added `reload`, `clear`, allowlisted `press`, `extract_text` (in-memory `{{vars.NAME}}`, dual secret blocking), `assert_not_visible`, `assert_not_text` (fails/blocks on HTTP ≥ 400 load errors), and scoped `assert_network_status` (sanitized in-memory metadata only).
- **Auto-Explore A11y (`app/runners/site_crawler.py`, `app/services/site_crawl_service.py`)**: Runs `run_a11y_rules()` read-only during crawling with `AUTOMATED_A11Y_DISCLAIMER`.
- **Read-Only Form Discovery (`app/runners/form_discovery.py`)**: Exposed via `POST /api/v1/projects/{pid}/browser/discover-forms` (`READONLY_INSPECTION`, zero form submissions, emits `secret_ref: "APP_PASSWORD"` and `unresolved_questions`).
- **No-JSON Visual Workflow Builder (`ui/workflow_builder_helpers.py`, `ui/pages/9_Workflows.py`)**: Step editor, discovered-element picker, live Pydantic validation, revision editing, approval/replay, Python export, step evidence & screenshots, with `Advanced: Raw JSON Mode` retained.
- **End-to-End Traceability (`c7a1f3e9b210`)**: Added nullable `workflows.requirement_id` FK (`requirements.id`, `ON DELETE SET NULL`) alongside existing `workflows.case_id`. Completed chain `Requirement → Test Case → Workflow → Run → Finding → Bug Report`; exported in CSV/XLSX bug columns (`Linked Workflow`, `Linked Requirement`).
- **Docs:** [FUNCTIONAL_UPGRADE_REPORT.md](improvement/FUNCTIONAL_UPGRADE_REPORT.md), [FUNCTIONAL_ACCEPTANCE_REPORT.md](improvement/FUNCTIONAL_ACCEPTANCE_REPORT.md), [WORKFLOW_BUILDER_USER_GUIDE.md](improvement/WORKFLOW_BUILDER_USER_GUIDE.md).
