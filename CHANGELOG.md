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
