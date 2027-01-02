# TestPilot AI — Phase 0 Baseline Audit

**Date:** 2026-12-31
**Branch / Commit:** `main` @ `b8927e8` (`fix: close login browser before crawl to enforce NFR-03 single-browser RAM limit`)
**Remote Tags:** `v1.0.0` (`de3c111`), `v1.1.0` (`80211d8`)
**Working Tree:** Clean at start of audit
**Environment:** Windows x64, Python `3.12.13` (`.venv`), `7.65 GB` total RAM, `4` logical CPUs

---

## 1. Verified Baseline Execution Results

All numbers below were executed directly during this audit on `b8927e8`.

| Check | Command | Exit | Result |
|---|---|---:|---|
| Ruff lint | `.venv\Scripts\python.exe -m ruff check app ui demo tests` | 0 | `All checks passed!` (note: `E501`, `S101`, `B008` ignored in `pyproject.toml`) |
| Ruff format | `.venv\Scripts\python.exe -m ruff format --check app ui demo tests` | 1 | **74 files would be reformatted**, 61 already formatted |
| Static types | `.venv\Scripts\python.exe -m mypy app` | 0 | `Success: no issues found in 79 source files` |
| Automated tests | `.venv\Scripts\python.exe -m pytest -m "not ollama" -q --cov=app --cov-report=term-missing` | 1 | **`3 failed, 100 passed, 1 deselected, 1 warning`** (`128.24s`), **`89%` coverage** (`7,954` stmts, `901` missed) |
| Live Ollama test | Not executed in baseline (Ollama offline/disabled mode) | — | 1 test deselected (`-m "not ollama"`) |
| Alembic DB state | `.venv\Scripts\python.exe -m alembic current` / `heads` | 0 | `ae347fb4fadc (head)` matches local `data/testpilot.db` |
| App import latency | `from app.main import create_app` | 0 | **`4146.3 ms`** cold import |
| Baseline host RAM | `get_memory_snapshot()` | 0 | **`6.89 / 7.65 GB` (`90%`, status=`suspend`)**, Python RSS **`105.5 MB`**, Chromium `0.0 MB` (`0` procs) |
| Docker local | `Get-Command docker` | — | **Not installed locally** on this Windows host (last CI workflow file present: `.github/workflows/docker-smoke.yml`) |
| Security CLI tools | `Get-Command gitleaks, bandit, pip-audit` | — | **Not installed locally** in `.venv` or `PATH` |

### Baseline Test Failures (Verified Root Cause)

All 3 baseline failures share the **exact same real defect**: `Settings()` loads the operator's local `.env` (`MEMORY_PROFILE=low_memory`, `ENABLE_BROWSER=true`), and `tests/conftest.py` / unit tests do not isolate tests from `.env`:

1. `tests/integration/test_pilot_hardening.py::test_finding_evidence_statuses_health_memory_and_pilot_dashboard`
   - Expected default thresholds `{'warn_pct': 85, 'suspend_pct': 90, 'shutdown_pct': 95}`, got `.env`'s `low_memory` `{'warn_pct': 75, 'suspend_pct': 85, 'shutdown_pct': 92}`.
2. `tests/unit/test_memory_safeguards.py::test_memory_profiles_and_hard_emergency_cleanup_rail`
   - Expected `std.memory_profile == "standard"`, got `.env`'s `'low_memory'`.
3. `tests/unit/test_srs_v2_phase1.py::test_p1_08_capabilities_expose_experimental_status`
   - Expected `caps["phase_2_browser"] is False`, got `.env`'s `True`.

**Warning observed:** `StarletteDeprecationWarning: Using httpx with starlette.testclient is deprecated; install httpx2 instead.`

---

## 2. Installed Core Dependency Versions (Verified)

| Package | Installed | `pyproject.toml` declaration |
|---|---|---|
| `fastapi` | `0.168.5` | `fastapi>=0.115,<1.0` |
| `uvicorn` | `0.58.0` | `uvicorn[standard]>=0.30,<1.0` |
| `streamlit` | `1.69.0` | `streamlit>=1.38,<2.0` |
| `sqlalchemy` | `2.1.10` | `sqlalchemy>=2.0.30,<3.0` |
| `alembic` | `1.20.1` | `alembic>=1.13,<2.0` |
| `pydantic` | `2.14.4` | `pydantic>=2.8,<3.0` |
| `pydantic-settings` | `2.16.4` | `pydantic-settings>=2.4,<3.0` |
| `httpx` | `0.29.0` | `httpx>=0.27,<1.0` |
| `playwright` | `1.66.1` | **Missing from `pyproject.toml` optional extras** |
| `pillow` | `11.3.0` | `pillow>=10.4,<12.0` |
| `openpyxl` | `3.1.5` | `openpyxl>=3.1,<4.0` |
| `jsonschema` | `4.26.0` | Transitive only (not directly declared) |
| `pypdf` | `5.9.0` | `pypdf>=4.3,<6.0` |
| `python-docx` | `1.2.0` | `python-docx>=1.1,<2.0` |
| `python-dotenv` | `1.2.5` | `python-dotenv>=1.0,<2.0` |
| `pytest` / `pytest-cov` | `8.4.2` / `6.3.0` | dev extra |
| `ruff` / `mypy` | `0.17.8` / `1.20.2` | dev extra |

---

## 3. Existing Evaluation Artifacts on Disk (Verified)

| Artifact | Recorded Result | Notes |
|---|---|---|
| `eval/phase1b_evaluation_summary.json` | `qwen2.5:1.5b`: `7/30` usable (`66.6/100` avg on 23 returned), `100%` traceability, `0` severe contradictions, `1` timeout | **`FAIL` / `EXPERIMENTAL`** (NFR-07 unmet) |
| `eval/blind_holdout_results.json` | 54 unseen scenarios: `33 TP, 1 FP, 4 FN, 16 TN` (`97.1%` P / `89.2%` R / `93.0%` F1) | Historical artifact from `a2d6b2f` |
| `eval/pilot_hardening_frozen_results.json` | 34 scenarios: `25 TP, 0 FP, 1 FN [UI-04], 8 TN` (`100.0%` P / `96.2%` R / `98.1%` F1) | Preserved untouched |
| `eval/pilot_hardening_corrected_results.json` | 34 scenarios: `26 TP, 0 FP, 0 FN, 8 TN` (`100.0%` P / `100.0%` R / `100.0%` F1) | Unique `cssSelector()` fix |

*These historical artifacts were read from disk, not re-executed during Phase 0.*

---

## 4. Verified Security, Reliability, Architecture & Release Defects

Every item below was directly verified by inspecting source files in `b8927e8`:

### Critical / High Security Gaps
1. **No read-only HTTP method/mutation guard in browser network interception** (`app/runners/browser.py::_install_scope_guard`, `app/runners/site_crawler.py`). Only origin/path prefixes, pre-DNS 3xx redirects, popups, downloads, and service workers are blocked. An in-scope page can still initiate `POST`/`PUT`/`PATCH`/`DELETE` via `fetch()`, `XMLHttpRequest`, `sendBeacon()`, GraphQL mutations, WebSockets, or form submissions during read-only crawling/inspection.
2. **No dedicated SSRF validator** (`app/runners/policy_adapter.py::is_url_in_scope`, `app/policy/scope.py`). Checks `scheme`, `netloc`, and path prefix only — no explicit protection against cloud metadata endpoints (`169.254.169.254`, `metadata.google.internal`), alternate IP representations (hex/octal/decimal integer), IPv6 loopback/mapped bypasses, embedded URL credentials (`user:pass@host`), unapproved private networks, or DNS rebinding checks (while still permitting explicit `local` dev environments).
3. **Cross-environment session reuse gap in site crawler** (`app/services/site_crawl_service.py:67-68`). When `session_id` is passed to `run_supervised_site_crawl()`, it loads `BrowserSession` scoped by `project_id` but does **not** verify `bs.environment_id == environment_id`.
4. **API response byte limit enforced after buffering full body** (`app/runners/api.py:160-200`). Uses `client.request(...)` and slices `resp.content[:MAX_RESPONSE_BYTES]` after download rather than streaming with an abort cap (unlike `fetch_openapi_spec_from_env` which already uses `client.stream(...)`).
5. **Redaction is not centralized across all outputs** (`app/policy/redaction.py`, `app/runners/api.py`, `app/services/api_lab_service.py`, `app/services/exports.py`). `api.py` has its own `_redact_text` and `_SENSITIVE_HEADER_KEYS`; `exports.py` applies formula escaping (`sanitize_spreadsheet_cell`) but does **not** apply `redact_text()` before exporting CSV/XLSX; no configurable custom secret pattern list; no structured logging sanitizer.
6. **Generated Playwright export bug** (`app/runners/contracts.py:168`). Uses `os.environ[...]` when `secret_ref` is set, without emitting `import os`.

### Architecture, Reliability & Low-Resource Gaps
7. **Linux/macOS memory telemetry is a stub** (`app/policy/memory.py:89`). `_read_windows_telemetry()` returns all zeros on non-Windows platforms, so low-memory safeguards are inactive in Docker and GitHub Codespaces.
8. **Outcome taxonomy mismatch**: `RunOutcome` has `not_run/pass/fail/blocked/skipped`, while runners also emit `observed` and `canceled` — missing standardized `ERROR`, `INCONCLUSIVE`, and unified outcome semantics across DB/API/UI.
9. **No structured JSON logging / correlation-ID formatter**: Logging uses plain strings without unified `request_id`/`job_id`/`project_id`/duration/error_category fields or automatic log sanitization.
10. **Lowest-covered modules (baseline)**: `ui_runner.py` (`32%`), `browser.py` (`45%`), `session_manager.py` (`49%`), `site_crawler.py` (`49%`), `openapi_import.py` (`75%`), `reporting_service.py` (`83%`), `postman_import.py` (`83%`), `agent_service.py` (`84%`), `api_assertions.py` (`84%`).

### AI, QA Detection, Docs & DevOps Gaps
11. **No deterministic classical test-design generator** (EP, BVA, decision tables, state transitions, pairwise) wired into a hybrid deterministic + AI pipeline with comparative dev vs. holdout evaluation.
12. **Version mismatch across repository**: `pyproject.toml` and `app/__init__.py` say **`0.1.0`**, `README.md` mixes `v1.0.0` and `v1.1.0`, and `Dockerfile` comment says `v1.0.0`.
13. **Missing governance/release files**: `LICENSE`, `SECURITY.md`, `CONTRIBUTING.md`, `CHANGELOG.md` are all absent.
14. **CI is smoke-test-only**: Only `.github/workflows/docker-smoke.yml` exists — no Ruff, format check, mypy, unit/integration/migration pytest, coverage, or security scan workflow.
15. **Test isolation bug**: `tests/conftest.py` does not override/disable `.env` loading, causing 3 tests to fail on machines with a customized `.env`.
16. **Dockerfile `CMD` vs `docker-compose.yml` discrepancy**: `Dockerfile` binds `127.0.0.1:8000` (unreachable from sibling `ui` container if run standalone), while `docker-compose.yml` overrides to `0.0.0.0:8000` behind host `127.0.0.1:8000:8000`. Document minimal vs. browser vs. AI modes clearly.

---

## 5. Assumptions vs. Verified Facts

- **Verified:** All test results, lint/type checks, import latency, host RAM, file gaps, and code defects above.
- **Not verified in Phase 0 (assumed pending later phases):** Live Docker build (Docker unavailable locally; rely on GitHub Actions workflow definitions only unless run remotely), live Ollama inference (not run in baseline; keep offline-first default), external website behavior (never contact `gocotechnology.in` without explicit authorization).
