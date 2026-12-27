# TestPilot AI — SRS v2.0 Phase 4 Acceptance Report

**Phase**: Phase 4 — API Testing Laboratory (`P4-01`–`P4-10`)
**Date**: 27 December 2026
**Base commit**: `f59ac8a` (`phase3: SRS v2.0 UI, Text & Input Validation (P3-01..P3-10)`)
**Migration**: `5a29894e88fe -> 21ea7b1ec75c` (`phase4 api lab collections requests runs`) applied forward-only to `data/testpilot.db`
**Phase 5 status**: **Not started** (awaiting product owner review & approval)

## 1. Delivered Components
- **Forward Alembic migration (`21ea7b1ec75c`)**: Added `api_collections`, `api_requests`, `api_request_revisions`, `api_approvals`, `api_runs`, `api_run_results`.
- **Typed assertion engine & input variants** (`app/inspections/api_assertions.py` — `P4-05`, `P4-06`): Safe dot/bracket JSON path resolver (zero `eval()`), operators `status_eq`, `header_exists`, `header_eq`, `json_valid`, `json_exists`, `json_type` (distinguishes `boolean` from `number`), `json_eq`, `json_count_eq`, `json_count_gte`, `duration_lt_ms` (labeled as measurement, not auto-defect). Empty assertion lists return `observed` (never a fabricated `pass`).
- **Static Postman v2.1 importer** (`app/runners/postman_import.py` — `P4-02`): Recursively maps folders & requests into drafts with zero network calls, zero script execution, absolute-origin stripping, sensitive header/auth blocking (mapped to named `secret_ref` placeholders), and explicit warnings for skipped scripts and unresolved `{{vars}}`.
- **Safe bounded HTTPX runner** (`app/runners/api.py` — `P4-01`, `P4-03`, `P4-04`): Method allowlist (`GET`/`HEAD` read-only; mutations require dual env + approval opt-in), relative path & traversal guard, missing-secret blocking before socket open, runtime-only Bearer/Basic substitution, redaction of sensitive headers & secret values, `follow_redirects=False` with manual scope check (out-of-scope 3xx blocked), zero auto-retries, 256 KB body read cap.
- **Domain service & gated API (`ENABLE_API_LAB=true`)**: `app/services/api_lab_service.py`, `app/api/api_lab_routes.py` (mounted in `app/main.py`; returns `503` when disabled). Includes single-use hash-bound approvals, revision history, browser-observation-to-draft conversion (`P4-09`, never auto-replayed), run comparison (`P4-10`), and UTF-8 BOM CSV export with formula-injection protection.
- **Streamlit UI**: `ui/pages/13_API_Lab.py` (Requests & Execute with ephemeral password inputs, Static Postman v2.1 Import, Run History / Compare / CSV Export).
- **Synthetic fixture API endpoints** (`demo/sample_qa_site/app.py`): `/api/orders/invalid-json`, `/api/orders/redirect-outside`, `/api/auth-echo` (never echoes token), `/api/orders/create` (`POST` 201/422), `/api/orders/slow` (120 ms).

## 2. Acceptance Matrix (`AT4-01` – `AT4-05`, Real HTTPX vs Localhost Fixture)

| Test | Result | Observed Evidence |
|---|---|---|
| `AT4-01` Static Postman v2.1 import | **PASS** | Mapped 2 requests, flagged skipped test script, `executed_on_import=False`, zero credentials imported |
| `AT4-02` Healthy/flawed responses, malformed JSON, latency | **PASS** | Healthy GET = **`pass`**; flawed (`missing id`, `string total`) = **`fail`** with Finding; malformed JSON = **`fail`**; slow endpoint (`>=80ms` vs `30ms` threshold) = **`fail`** |
| `AT4-03` Scope, redirect, secret, mutation & approval guards | **PASS** | Consumed approval replay = HTTP `400` (`approval_consumed`); out-of-scope 302 = **`blocked`** (`out_of_scope_redirect`); missing secret = **`blocked`** (`missing_secret`); valid Bearer token = **`pass`** with zero token leak in response/logs/export; POST blocked on RO env (`400`), allowed on RW env with explicit approval (`201`) |
| `AT4-04` Browser observation → unapproved API draft | **PASS** | `network_error` observation created `GET /api/broken-widget` draft with `approved=False`, `auto_replayed=False`, query string stripped |
| `AT4-05` Run comparison, redacted CSV export & project isolation | **PASS** | Healthy vs flawed comparison surfaced `changed=True`; CSV exported safely with zero leaked secret; cross-project export returned `404` |

## 3. Verification Results
- **`pytest -m "not ollama" --cov=app --cov-report=term-missing`**: **`72 passed, 1 deselected, 1 warning in 67.63s`** (**`89%` total coverage**, `5,537` stmts).
  - `app/api/api_lab_routes.py`: **`90%`**
  - `app/runners/api.py`: **`87%`**
  - `app/inspections/api_assertions.py`: **`84%`**
  - `app/services/api_lab_service.py`: **`83%`**
  - `app/runners/postman_import.py`: **`82%`**
  - `app/db/models.py`: **`100%`**
- **`ruff check --ignore E501,UP047 app ui demo tests`**: **`All checks passed!`**
- **`mypy app`**: re-verified after `info` narrowing fix (see turn output).

## 4. Issues Found & Fixed During Phase 4
1. **`ApiRequestReviseBody` required `name` on PATCH**: Inherited required `name: str` from `ApiRequestCreateBody`, causing HTTP `422` when revising without renaming. Fixed by declaring `name: str | None = None`.
2. **Mypy type-narrowing fixes**: Guarded `expected is None` before `float(expected)` in `app/inspections/api_assertions.py`, and narrowed `data.get("info")` and `data.get("auth")` in `app/runners/postman_import.py`.

## 5. Known Limitations & Next Step
- **External company APIs**: Not tested yet — synthetic localhost fixture only until an authorized QA origin/token is provided.
- **OpenAPI static import (`P4-08`)**: Marked optional in SRS v2.0; manual contract assertions and Postman v2.1 subset import are complete.
- **Independent AI quality gate (`NFR-07`)**: Remains **`FAILED / EXPERIMENTAL`** (unchanged; Phase 4 works fully without Ollama).
- **Recommended next phase**: **Phase 5 — Intelligent Bug Reporting and Personal QA Workspace (`P5-01`–`P5-10`)** — unified Findings inbox, convert reviewed Findings to defect drafts, test suites/results, retest workflows, daily/weekly reports, and coverage matrix.
