# TestPilot AI — SRS v2.0 Phase 2 Acceptance Report

**Phase**: Phase 2 — Website Testing Engine (`P2-01`–`P2-10`)
**Date**: 27 December 2026
**Base commit**: `7a2cd8f` (`phase1: SRS v2.0 stabilization (P1-01..P1-08)`)
**Migration**: `3bb1f99e3a66 -> e48de3e61c1b` (`phase2 browser workflows observations findings`) applied cleanly to `data/testpilot.db`
**Phase 3 status**: **Not started** (awaiting product owner review & approval)

## 1. Delivered Components
- **Synthetic localhost QA fixture** (`demo/sample_qa_site/app.py`): Login, Dashboard, Orders, Order Details (clean + flawed with `Save@@`, replacement char, broken image, JS `console.error`, HTTP `500` `/api/broken-widget`), Create Order, Search, `/api/orders/sample`, `/redirect-outside`.
- **Forward Alembic migration** (`e48de3e61c1b`): `browser_sessions`, `workflows`, `workflow_revisions`, `workflow_approvals`, `workflow_runs`, `workflow_run_steps`, `observations`, `findings`.
- **Runner layer (`app/runners/`)**:
  - `contracts.py` — strict Pydantic `ActionPlan`, `WebActionStep`, `LocatorSpec`, review-only `export_playwright_python()`.
  - `policy_adapter.py` — origin/path allowlist, `production`/`unknown` denial, canonical plan SHA-256, expiry & single-use approval checks.
  - `browser_inspect.py` — curated read-only DOM inspector (no raw HTML, passwords, or cookies).
  - `browser.py` — isolated ephemeral Playwright Chromium (`161.0.8219.4` v1260), route guard using `fetch(max_redirects=0)` to abort out-of-scope redirects **before DNS resolution**, popup/download/service-worker blocking, screenshot + sanitized console/network error capture, `PASS`/`FAIL`/`BLOCKED` outcomes.
- **Services & Gated API (`ENABLE_BROWSER`)**: `app/services/browser_service.py`, `app/api/browser_routes.py` (mounted in `app/main.py`).
- **Streamlit UI**: `ui/pages/8_Website_Inspector.py`, `ui/pages/9_Workflows.py`, `ui/pages/10_Findings.py`.

## 2. Acceptance Matrix (`AT2-01` – `AT2-06`, Real Playwright Chromium)

| Test | Result | Observed Evidence |
|---|---|---|
| `AT2-01` Capture flawed fixture page (DOM, screenshot, errors) | **PASS** | `controls_total >= 6`, `broken_images >= 1`, `console_error` + `network_error` captured, valid PNG downloaded, cross-project evidence `404` |
| `AT2-02` Isolated context, no personal cookies, secret redaction | **PASS** (automated) | Ephemeral Playwright context (`accept_downloads=False`, `service_workers="block"`), `secret_ref` redacted in step outcomes |
| `AT2-03` Healthy workflow `PASS` + flawed workflow `FAIL` | **PASS** | Healthy `/orders` → `Sample order` → heading `Order details` = **`pass`**; flawed page = **`fail`** (`error_category="assertion"`) with PNG screenshot |
| `AT2-04` Scope/redirect/consumed-approval blocking | **PASS** | Unapproved `scope_confirmed=False` → `400`; external URL → `400`; `/redirect-outside` → `400` aborted pre-DNS; consumed single-use approval → `400` |
| `AT2-05` Missing locator classification | **PASS** | Missing button returns **`blocked`** (`error_category="locator"`), NOT `fail` |
| `AT2-06` AI-off operation, Python export, Finding review | **PASS** | Executed with `ai_provider="disabled"`, Python export labeled `REVIEW-ONLY`/`UNVERIFIED`, Finding reviewed `NEW` → `CONFIRMED` |

## 3. Verification Results
- **`pytest -m "not ollama" --cov=app --cov-report=term-missing`**: **`52 passed, 1 deselected, 1 warning in 82.85s`** (**`90%` total coverage**, `4,046` stmts).
  - `browser_inspect.py` **`100%`**, `policy_adapter.py` **`94%`**, `browser_service.py` **`85%`**, `browser_routes.py` **`80%`**, `contracts.py` **`79%`**, `browser.py` **`41%`** (note: `select`/`check`/`wait_for`/`assert_value` and timeout/cancel branches are implemented but not all exercised in this single fixture test).
- **`ruff check --ignore E501,UP047`**: clean.
- **`mypy app`**: **`Success: no issues found`** across all 45 source files.

## 4. Defect Found & Fixed During Phase 2
- **Out-of-scope HTTP 302 redirect bypass (`ERR_NAME_NOT_RESOLVED`)**: Chromium initially followed `/redirect-outside` to `https://example.invalid/blocked` before the post-`goto` check ran. Fixed `_install_scope_guard()` in `app/runners/browser.py` to intercept navigation requests with `route.fetch(max_redirects=0)`, validate the `Location` header against allowed origins/paths, and abort before DNS resolution.

## 5. Known Limitations & Next Step
- **External company websites**: Not tested yet — synthetic localhost fixture only until you explicitly authorize a QA origin/account.
- **Manual headed capture UX**: `capture_page_snapshot()` launches an isolated headless snapshot per checkpoint URL; keeping a persistent interactive headed Chromium tab open across multiple UI clicks is deferred for a lightweight polish pass if needed.
- **Independent AI quality gate (`NFR-07`)**: Remains **`FAILED / EXPERIMENTAL`** (unchanged; Phase 2 does not depend on Ollama).
- **Recommended next phase**: **Phase 3 — UI, Text and Input Validation Testing (`P3-01`–`P3-10`)** — extra characters/punctuation (`Save@@`, replacement chars), responsive viewports (`1440×900`, `768×1024`, `390×844`), broken-image/overflow layout rules, Pillow visual baseline diffs, and controlled non-submitting field-validation matrices.
