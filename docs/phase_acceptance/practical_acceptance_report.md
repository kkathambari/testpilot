# TestPilot AI — Practical Acceptance & Hardening Report

**Date**: 27 December 2026
**Commit baseline audited**: `af70ade` (SRS v2.0 Phases 1–6 complete)
**Database revision**: `09d1f585463f` (`PRAGMA integrity_check == 'ok'`)
**Host hardware**: Windows x64 · **`7.65 GB` total RAM** · `4` logical CPUs · Python `3.12.13` · Playwright Chromium `161.0.8219.4` (v1260)

> **Honest Readiness Verdict**: **CONDITIONAL PASS for controlled local / authorized QA workstation use (deterministic Phases 2–6 + manual Phase 1).**
> **NOT declared production-ready** and **NOT yet validated against an external company website/API**. Free-form small-model AI test-case generation (`NFR-07`) remains **`FAILED / EXPERIMENTAL`** (`7/30` usable on `qwen2.5:1.5b` in Phase 1B).

---

## 1. Confirmed Defects Discovered & Fixed During Hardening

| # | Severity | Defect Discovered | Root Cause | Fix Applied | Verified |
|---|---|---|---|---|---|
| 1 | **High** | Invalid workflow `ActionPlan` returned **unhandled HTTP `500`** instead of `422` | `create_workflow()` / `revise_workflow()` did not catch `pydantic.ValidationError` | Caught `PydanticValidationError` in `app/services/browser_service.py` and raised structured `ValidationError` (`422` + `field_errors`) | `invalid_workflow_returns_422_not_500: true` |
| 2 | **Medium** | False `FAIL` on compliant HTML5 `required` text input with whitespace-only `"   "` | Native HTML5 `checkValidity()` does not trim whitespace | `app/inspections/input_cases.py`: whitespace-only on `html_attribute` now yields `expected_valid=None` (`candidate`) unless `constraint_source == "approved_business_rule"` | `INP-CLEAN-1`: `FP` → `TN` |
| 3 | **Medium** | False `FAIL` on compliant HTML5 `maxlength="20"` input with 21-char string | Browsers enforce `maxlength` by silently truncating rather than failing `checkValidity()` | `app/runners/ui_runner.py`: detects `max_attr > 0 and len(value) > max_attr and actual_length <= max_attr` as enforced | `INP-CLEAN-1`: `FP` → `TN` |
| 4 | **Low** | Stale sidebar label `"Phase 1"` / `"Phases 2–4 disabled"` | Hardcoded text in `ui/api_client.py` | Dynamically displays active SRS v2.0 modules from `/health` capabilities | Verified via Ruff/mypy |
| 5 | **Low** | Stale caption in `ui/pages/7_Settings_Health.py` | Claimed Phases 2–6 unimplemented | Updated to list actual `.env` toggles (`ENABLE_BROWSER`, `ENABLE_UI_CHECKS`, `ENABLE_API_LAB`, `ENABLE_REPORTING`, `ENABLE_AGENT`) | Verified via Ruff/mypy |
| 6 | **Low** | Dashboard (`ui/Home.py`) lacked links to enabled Phase 2–6 pages | Only linked Phase 1 pages | Added conditional `Active Testing Modules` links when capability flags are `true` | Verified via Ruff/mypy |

*Additional hardening observations (not code defects)*:
- **No `.env` file exists yet** (only `.env.example`): fresh launches keep `ENABLE_*=false` (`503`) by design (`test_p1_08_capabilities_expose_experimental_status` asserts default-off). Create `.env` using Section 7 below before daily use.
- **Streamlit Windows onboarding prompt**: If `~/.streamlit/credentials.toml` is missing/read-only, Streamlit blocks on `Email:` even under `--server.headless true`. Pre-create `[general]\nemail = ""` in `%USERPROFILE%\.streamlit\credentials.toml` (handled automatically if run outside restricted sandboxes once initialized).
- **Benchmark fixture note**: HTML collapses unstyled consecutive spaces (`<p>Order  Summary</p>` renders as single space); benchmark updated to `style="white-space:pre;"` so double spacing is visibly rendered.

---

## 2. Labeled 34-Defect + 12 Clean-Control Benchmark Results

Dataset: [eval/practical_acceptance_benchmark.json](../../eval/practical_acceptance_benchmark.json) · Results: [eval/practical_acceptance_benchmark_results.json](../../eval/practical_acceptance_benchmark_results.json) · Runner: [scripts/run_practical_acceptance.py](../../scripts/run_practical_acceptance.py)

### Before Fixes (Initial Run)
- **Overall**: `TP=33, FP=1, FN=1, TN=11` → **Precision `97.1%`, Recall `97.1%`**
- Issues surfaced: `INP-CLEAN-1` false positive (`2` false fails on compliant HTML5 input), `TXT-05` unstyled HTML collapsed space, and benchmark route typo `/api/orders/redirect-outside` (404 instead of 302).

### After Fixes (Verified Run — Real Playwright Chromium + Pillow + HTTPX)

| Category | Defects | Clean Controls | TP | FP | FN | TN | Precision | Recall |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Workflow** (Playwright) | 4 | 2 | 4 | 0 | 0 | 2 | **100.0%** | **100.0%** |
| **Text Inspection** (Tamil/₹/™ preserved) | 10 | 4 | 10 | 0 | 0 | 4 | **100.0%** | **100.0%** |
| **UI Layout & Visual Diff** (`1440×900` & `390×844`) | 6 | 2 | 6 | 0 | 0 | 2 | **100.0%** | **100.0%** |
| **Input Validation Matrix** (non-submitting) | 6 | 2 | 6 | 0 | 0 | 2 | **100.0%** | **100.0%** |
| **API Validation** (HTTPX typed assertions) | 8 | 2 | 8 | 0 | 0 | 2 | **100.0%** | **100.0%** |
| **TOTAL** | **34** | **12** | **34** | **0** | **0** | **12** | **100.0%** | **100.0%** |

> *Scope caveat*: This benchmark measures deterministic detection against controlled seeded defects on localhost. Real company websites have dynamic JS SPAs, custom design systems, Shadow DOM, SSO redirects, and localization quirks that will produce lower precision/recall and require rule exceptions / manual triage.

### Human Correction Effort Across 34 Detected Issues
| Required Human Action | Count | Meaning |
|---|---:|---|
| `confirm_bug` | 22 | Clear asserted/observed defect ready to promote to Draft Bug |
| `clarify_expected` | 9 | Heuristic text/clipped candidates with no approved spec (never auto-confirmed) |
| `triage_locator` | 1 | `WF-02` correctly classified `blocked` (missing locator, not product defect) |
| `review_visual_diff` | 1 | Visual change (`22.373%`) requires tester confirmation vs intentional redesign |
| `review_latency` | 1 | Measured `duration_lt_ms` breach (observation, not automatic backend bug) |
| `false_positives_to_dismiss` | **0** | Clean controls produced zero false alarms |

---

## 3. Captured Real Screenshots (Playwright Chromium)
- [flawed_1440x900.png](practical_acceptance_artifacts/flawed_1440x900.png) — desktop capture showing seeded text, broken image, clipped label, unlabeled input
- [flawed_390x844.png](practical_acceptance_artifacts/flawed_390x844.png) — mobile viewport capture showing horizontal overflow and offscreen button (`Offscreen Next`), with Tamil `வணக்கம் வாடிக்கையாளர்`, `₹100.00`, and `SampleShop™` intact
- [clean_1440x900.png](practical_acceptance_artifacts/clean_1440x900.png) — clean baseline screenshot (zero text/layout findings)
- [visual_diff_highlight.png](practical_acceptance_artifacts/visual_diff_highlight.png) — Pillow red diff overlay highlighting heading shift and background change (`22.373%`)

---

## 4. Security & Enforcement Verification (`8/8` PASS)

| Check | Result |
|---|---|
| `invalid_workflow_returns_422_not_500` | **PASS** (`true`) |
| `out_of_scope_origin_blocked` (Playwright UI scan → `https://example.invalid/blocked`) | **PASS** (`true`) |
| `httpx_out_of_scope_redirect_blocked` (HTTP 302 → `https://example.invalid/blocked-test`) | **PASS** (`true`) |
| `bearer_secret_absent_in_api_response` | **PASS** (`true`) |
| `bearer_secret_absent_in_db` (raw SQLite bytes scanned) | **PASS** (`true`) |
| `single_use_approval_replay_blocked` (`400 approval_consumed`) | **PASS** (`true`) |
| `cross_project_findings_isolated` (`[]` on second project) | **PASS** (`true`) |
| `finding_to_bug_draft_created` (`status="Draft"`, never auto-confirmed) | **PASS** (`true`) |

---

## 5. Live Startup, Feature Flags & Windows 8 GB Resource Measurements

### Service Startup (All 5 `ENABLE_*=true`, `AI_PROVIDER=disabled`)
- **FastAPI startup**: **`6.06 s`**
- **Streamlit UI startup**: **`12.69 s`** (HTTP `200`, with writable `~/.streamlit/credentials.toml`)
- **Capability endpoints**: `/health`, `/browser/capability`, `/inspections/capability`, `/api-lab/capability`, `/reporting/capability`, `/agent/capability` → **ALL HTTP `200`**
- **Health payload**: `db_migration="09d1f585463f"`, `db_integrity_ok=true`, `ai_provider="disabled"`, all 6 `phase_*` flags `true`

### Resource Consumption (Real 8 GB Windows Laptop)
- **Host RAM**: **`7.65 GB` total** (`0.65–1.05 GB` available during testing; **`86–91%` system memory load**)
- **Logical CPUs**: `4` threads
- **Full 46-item live benchmark execution**:
  - Total wall time: **`56.97 s`**
  - Python CPU time: **`4.14 s`**
  - Dual-viewport Playwright scan (`1440×900` + `390×844` + screenshots + rules): **`1,780 ms`** (`1.78 s`)
- **Operational guidance on 8 GB RAM**: Run with **`AI_PROVIDER=disabled`** during Playwright/API testing. Do not run `qwen3:4b` concurrently with Chromium (memory contention).

---

## 6. Automated Regression Suite & Raw Logs
- **Pre-fix raw log**: [practical_acceptance_pytest.log](practical_acceptance_pytest.log) — **`77 passed, 1 deselected, 1 warning in 123.71s`** (**`89%` coverage**, `6,403` stmts)
- **Post-fix raw log**: [practical_acceptance_pytest_post_fix.log](practical_acceptance_pytest_post_fix.log) — **`77 passed, 1 deselected, 1 warning in 72.48s`** (**`89%` coverage**, `6,418` stmts)
- **Ruff (`app ui demo tests scripts`)**: **`All checks passed!`**
- **Mypy (`app`)**: **`Success: no issues found in 62 source files`**

---

## 7. Known Limitations & Reproducible Setup

### Remaining Limitations
1. **External company targets untested**: All live browser/API checks ran against controlled localhost fixtures. Company QA UAT requires written scope approval and authorized non-production test credentials.
2. **AI generation quality (`NFR-07`)**: Remains **`FAILED / EXPERIMENTAL`** (`7/30` usable on `qwen2.5:1.5b` in Phase 1B). Do not treat unreviewed AI-generated test cases as verified specs.
3. **Headed interactive login session**: Current `capture_page_snapshot()` launches an isolated Chromium context per checkpoint capture; persistent headed multi-click manual browsing in a single browser window is a future ergonomic enhancement.
4. **No OpenAPI static importer (`P4-08`) / no OCR / no vision LLM / no Android Appium**: Intentionally omitted/optional in SRS v2.0 for 8 GB CPU-only stability.
5. **Coverage tracing**: `app/runners/browser.py` (`41%`) and `app/runners/ui_runner.py` (`37%`) under-report because Playwright executes callbacks inside greenlets/driver threads.

### Reproducible Setup (Windows PowerShell)
```powershell
# 1. Create .env from template and enable deterministic Phases 2-6
Copy-Item .env.example .env
# Edit .env to set:
#   AI_PROVIDER=disabled
#   ENABLE_BROWSER=true
#   ENABLE_UI_CHECKS=true
#   ENABLE_API_LAB=true
#   ENABLE_REPORTING=true
#   ENABLE_AGENT=true

# 2. Optional: pre-create Streamlit credentials file to avoid headless Email prompt
New-Item -ItemType Directory -Force -Path "$env:USERPROFILE\.streamlit" | Out-Null
"[general]`nemail = `"`"" | Set-Content "$env:USERPROFILE\.streamlit\credentials.toml" -Encoding UTF8

# 3. Start TestPilot AI (API:8000, Worker, UI:8501)
.\scripts\start.ps1

# 4. Re-run this exact 34-defect practical benchmark anytime
$env:PYTHONPATH="."; .venv\Scripts\python.exe scripts\run_practical_acceptance.py

# 5. Re-run full offline regression suite
.venv\Scripts\python.exe -m pytest -m "not ollama" -v --cov=app --cov-report=term-missing
```
