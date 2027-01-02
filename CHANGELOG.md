# Changelog

All notable changes to TestPilot AI follow [Semantic Versioning](https://semver.org/).

## [1.2.0] — 2026-12-31 (unreleased local branch `feat/release-quality-hardening`)

### Security
- Added 4-mode browser network policy (`app/policy/network_policy.py`) separating `readonly_discovery`, `readonly_inspection`, `approved_execution`, and `authorized_mutation`. Read-only discovery blocks `POST`/`PUT`/`PATCH`/`DELETE`, GraphQL mutations (POST & GET), WebSockets, `sendBeacon`/ping, and form submissions at both DOM init-script and Playwright route layers, failing closed on error.
- Added dedicated SSRF validator (`app/policy/ssrf.py`) wired into `app/runners/policy_adapter.py` and `app/runners/api.py`, blocking cloud metadata endpoints, alternate IP encodings (hex/octal/decimal/short/IPv4-mapped IPv6), embedded URL credentials, encoded hosts, path traversal, and unapproved loopback/private networks while preserving explicitly configured local dev environments.
- Fixed cross-environment browser session reuse gap in `app/services/site_crawl_service.py` (`cross_environment_session_denied`).
- Centralized secret redaction (`app/policy/redaction.py`) with configurable custom regex patterns, JWT/API-key/password/query/header/HTML scrubbing, `redact_for_export()` wired into CSV/XLSX exports, and `SanitizingLogFilter`.
- Fixed `app/runners/api.py` to enforce `MAX_RESPONSE_BYTES` via streaming abort (`client.stream`) instead of buffering full oversized responses into memory; added 1 MB request body and 50-header caps.
- Added screenshot privacy helpers (`is_auth_like_route`, `apply_manual_masks`, `estimate_sensitive_evidence_warnings`) and best-effort `secure_delete_file()`.
- Fixed Playwright export bug (`app/runners/contracts.py`) missing `import os` when `secret_ref` is used.
- Added `SECURITY.md` with honest threat model and residual risk disclosure.

### Reliability & Architecture
- Added standardized outcome taxonomy (`app/domain/outcomes.py`: `PASS`, `FAIL`, `BLOCKED`, `ERROR`, `SKIPPED`, `INCONCLUSIVE`, `OBSERVED`, `CANCELLED`).
- Added structured JSON logging with correlation IDs and automatic secret redaction (`app/domain/logging_utils.py`), wired into FastAPI middleware and job worker.
- Added Linux `/proc/meminfo` & `/proc/self/status` telemetry reader in `app/policy/memory.py` for Docker and Codespaces.
- Added bounded job requeue helper `requeue_job_bounded()` in `app/jobs/queue.py`.
- Fixed `.env` test-isolation bug causing 3 baseline failures when local `.env` customized defaults.

### AI & Defect Detection
- Added classical deterministic test-design engine (`app/ai/test_design.py`): equivalence partitioning, boundary value analysis, decision tables, state transitions (chained arrows), and pairwise combinatorial covering arrays — zero LLM required.
- Fixed false positive in `app/ai/consistency.py` where non-password field lengths (e.g., username length 3) triggered password boundary contradictions.
- Added separate dev & holdout hybrid AI evaluation datasets and runner (`eval/hybrid_ai_eval_*.json`, `scripts/run_hybrid_ai_eval.py`).
- Added unified defect taxonomy (`app/inspections/taxonomy.py`) separating severity from confidence.
- Added zero-dependency deterministic accessibility checks (`app/inspections/accessibility.py`) with explicit WCAG limitation disclaimer.

### Final Quality, Security, AI Reliability & Pilot Validation
- Fixed P2 defects **D-08** (`ui/pages/5_Bugs.py` defaults to Manual Bug Entry when AI is disabled/unavailable via `ui/bugs_helpers.py`), **D-09** (`a11y.missing_label` classified as `accessibility_finding`), **D-10** (`Model: (none)` and monitoring-only vs enforced RAM shutdown messaging), and **D-11** (replaced deprecated Pillow `Image.getdata()` with `get_flattened_data()`).
- Fixed CI/reliability defects **D-01/D-02** (isolated `_IsolatedSettings` in unit tests), **D-04** (private `ctypes.WinDLL` handles preventing singleton collision), **D-05** (soak runner strict HTTP validation classifying `429` as `safety_suspended`, exit `2`), and **D-06** (`sys.path` bootstrapping in `scripts/run_stability_soak.py`).
- Added pinned **Gitleaks `v8.24.2`** CI job (`secret-scan`, `fetch-depth: 0`, `--redact`, `--exit-code 1`), `.gitleaks.toml`, PEM private-key redaction, and `docs/improvement/SECURITY_AUDIT_REPORT.md` documenting full `CVE-2026-137940` analysis.
- Strengthened `app/ai/consistency.py` with semantic `privacy_email_disclosure`, `authorization_violation`, assertion specificity, test-type alignment, unsupported HTTP code, and execution-feasibility checks; bumped prompt to `v3.2`; added `eval/ai_reliability_dev_30.json` and `eval/ai_reliability_holdout_10.json`; fixed `D-12` in `app/ai/test_design.py`; documented deterministic + live `qwen2.5:1.5b` holdout results in `eval/AI_RELIABILITY_REPORT.md`.
- Added 5 reproducible non-production pilot scenarios (`scripts/run_pilot_scenarios.py`, `docs/pilots/`): `5/5` automated ground-truth passed; external human pilot sessions explicitly remain `NOT RUN`.

### Production Integration & Dependency Remediation
- Upgraded `pillow==11.3.0 → 13.0.0`, `pypdf==5.9.0 → 7.4.2`, and `pytest==8.4.2 → 9.2.0` (`pyproject.toml`, `requirements.lock`), eliminating **183** known advisories down to **0 actionable** (1 documented upstream exception: `CVE-2026-137940` for unused `PIL.ImageMath`), and removed `continue-on-error: true` from `pip-audit` in `.github/workflows/ci.yml`.
- Wired `app/ai/test_design.py` into `POST /api/v1/projects/{pid}/design/generate` (default `deterministic`, plus `ollama` and `hybrid`), `POST /api/v1/projects/{pid}/design/save-drafts`, and `ui/pages/3_Test_Design.py` (with Decision Table & Pairwise inputs and editable draft preview).
- Wired `app/inspections/accessibility.py` (`run_a11y_rules`) into `PHASE3_SCAN_SCRIPT`, `app/services/inspections_service.py`, and `ui/pages/11_UI_Text_Checks.py` (with `READONLY_INSPECTION` policy and explicit WCAG disclaimer).
- Wired `app/inspections/taxonomy.py` (`classify_rule_to_category`) into `inspections_service.py`, `reporting_service.py`, `browser_routes.py`, and `ui/pages/10_Findings.py` (keeping severity, priority, confidence, category, reproducibility, and environment separate).
- Wired `app/domain/outcomes.py` (`normalize_outcome`, `OUTCOME_DESCRIPTIONS`) into `reporting_service.py::list_runs_with_metrics()` and `browser_routes.py::api_list_workflow_runs()`.
- Wired `app/jobs/queue.py::requeue_job_bounded()` into `app/jobs/worker.py::execute_job()` (retry transient errors only, `DEFAULT_MAX_JOB_RETRIES=2`) and exposed `POST /api/v1/jobs/{job_id}/retry`.
- Wired `estimate_sensitive_evidence_warnings()`, `apply_manual_masks()`, and `secure_delete_file()` into `browser_routes.py` (`GET .../evidence-privacy/{key:path}`, `POST .../evidence-mask/{key:path}`, `DELETE .../evidence/{key:path}`) and `ui/pages/10_Findings.py` with honest SSD erasure caveats.
- Lazy-imported `openpyxl.Workbook` (`app/services/exports.py`) and `pypdf`/`python-docx` (`app/evidence/extractors.py`), cutting 5-rep cold import median from `6444.73 ms` to `3091.57 ms` (−52.0%) and RSS from `108.5 MB` to `86.0 MB` (−20.7%).
- Fixed metric label truncation in `ui/pages/7_Settings_Health.py` (`Host RAM` / `Chromium RSS` with `delta`) and added `tests/integration/test_production_integration.py`.
- Re-captured verified real UI screenshots for `dashboard`, `test_design`, `ui_text_checks`, `findings`, and `settings_health`.

### UX, DevOps & Governance
- Enhanced Dashboard (`ui/Home.py`) with live AI provider/RAM/safety-rail status banner, Phase 5 metrics row, and guided 13-step QA workflow checklist.
- Captured real running Streamlit UI screenshots into `docs/screenshots/`.
- Added full CI workflow (`.github/workflows/ci.yml`), `LICENSE` (MIT), `CONTRIBUTING.md`, `CHANGELOG.md`, and synchronized package/app/README/Dockerfile versions to `1.2.0`.

## [1.1.0] — 2026-12-28
- Added RAM-only in-memory staging Playwright auth state (`app/runners/auth_state_store.py`) with TTL and metadata-only APIs.
- Added static OpenAPI 3.x / Swagger 2.0 JSON importer and idempotent re-sync preserving user assertions/headers (`app/runners/openapi_import.py`).
- Added GitHub Codespaces devcontainer configuration (`.devcontainer/devcontainer.json`).

## [1.0.0] — 2026-12-28
- Modularized `app/db/models/` and `app/api/routes/` packages.
- Grouped 15-page Streamlit sidebar, Ollama CPU timeout warnings, Docker Compose packaging, and cross-platform bash scripts.
