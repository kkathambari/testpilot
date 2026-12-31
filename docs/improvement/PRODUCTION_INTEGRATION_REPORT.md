# Production Integration & Dependency Remediation Report — TestPilot AI

**Date:** 2026-12-31
**Branch:** `feat/release-quality-hardening` (local only — **NOT pushed, merged, or tagged**)
**Starting Validated Commit:** `1c67c14`
**Implementation Commits:** `3f0e217` (Phase 1 deps & CI), `6ea9a31` (Phase 2 test design), `81d6492` (Phases 3–8 wiring, lazy imports, UI fix, integration test)
**Scope:** Remediate vulnerable dependencies, wire all 7 previously standalone modules into live API/worker/UI workflows, optimize cold startup for 8 GB Windows hardware, verify complete regression/security gates, and refresh real UI screenshots and honest scoring.

---

## 1. Dependency Remediation (`3f0e217`)

| Package | Before | After (`requirements.lock`) | Advisories Before | Advisories After |
|---|---|---|---:|---:|
| `pypdf` | `5.9.0` | **`7.4.2`** | `104` | **`0`** |
| `pillow` | `11.3.0` | **`13.0.0`** | `77` | **`0` actionable** (`1` ignored: `CVE-2026-137940`) |
| `pytest` (dev) | `8.4.2` | **`9.2.0`** | `2` | **`0`** |
| **Total** | — | — | **`183`** | **`0` actionable (`1` ignored)** |

- **CI Enforcement:** Removed `continue-on-error: true` from `pip-audit` in `.github/workflows/ci.yml`; CI now fails on any new advisory.
- **Documented Exception (`CVE-2026-137940`):** Unpatched upstream `pillow==13.0.0` advisory in `PIL.ImageMath` (`INT32_MIN / -1`). TestPilot never imports `PIL.ImageMath`. Re-evaluate when Pillow releases a patched version.
- **Compatibility Check:** Verified `test_extractors.py` on `pypdf==7.4.2`, screenshot masking & visual diff on `pillow==13.0.0`, and full suite on `pytest==9.2.0` (`150/150` passed).

---

## 2. Previously Standalone Modules → Live Product Integration

All 7 modules flagged as unwired in [INDEPENDENT_VALIDATION_REPORT.md](INDEPENDENT_VALIDATION_REPORT.md) (`0` runtime callers at `1c67c14`) are now wired into live product routes/services/UI and covered by `tests/integration/test_production_integration.py`:

| Module / Function | Callers Before | Live Runtime Callers Now | User-Facing Surface |
|---|---:|---|---|
| `app/ai/test_design.py` (`generate_deterministic_cases`, `generate_decision_table`, `generate_pairwise_matrix`) | `0` | `app/api/routes/ai_jobs.py` (`POST /projects/{pid}/design/generate`, `POST /projects/{pid}/design/save-drafts`) | `ui/pages/3_Test_Design.py` (`deterministic` default, `ollama`, `hybrid`, Decision Table & Pairwise expanders, editable preview) |
| `app/inspections/accessibility.py` (`run_a11y_rules`, `AUTOMATED_A11Y_DISCLAIMER`) | `0` | `app/services/inspections_service.py::run_project_ui_scan()` + `app/runners/ui_runner.py::PHASE3_SCAN_SCRIPT` (`READONLY_INSPECTION`) | `ui/pages/11_UI_Text_Checks.py` (with explicit WCAG limitation disclaimer) |
| `app/inspections/taxonomy.py` (`classify_rule_to_category`, `normalize_confidence`, `normalize_severity`) | `0` | `app/services/inspections_service.py`, `app/services/reporting_service.py`, `app/api/browser_routes.py` | `ui/pages/10_Findings.py` (severity, priority, confidence, defect_category, reproducibility, environment kept separate) |
| `app/domain/outcomes.py` (`normalize_outcome`, `OUTCOME_DESCRIPTIONS`, `is_product_defect_outcome`) | `0` | `app/services/reporting_service.py::list_runs_with_metrics()`, `app/api/browser_routes.py::api_list_workflow_runs()` | Run history & API responses |
| `app/jobs/queue.py::requeue_job_bounded` | `0` | `app/jobs/worker.py::execute_job()` (`RETRYABLE_ERROR_CODES`, `DEFAULT_MAX_JOB_RETRIES=2`), `app/api/routes/ai_jobs.py` (`POST /jobs/{job_id}/retry`, 422 on non-retryable) | Background worker retry & API endpoint |
| `app/runners/screenshot_privacy.py` (`apply_manual_masks`, `estimate_sensitive_evidence_warnings`) | `0` | `app/api/browser_routes.py` (`GET .../evidence-privacy/{key:path}`, `POST .../evidence-mask/{key:path}`) | `ui/pages/10_Findings.py` evidence privacy workflow |
| `app/evidence/storage.py::secure_delete_file` | `0` | `app/api/browser_routes.py` (`DELETE .../evidence/{key:path}`, cross-project 404 isolation + honest SSD caveat) | `ui/pages/10_Findings.py` delete evidence action |

Verified recursively via PowerShell `Select-String` across `app/` and `ui/`.

---

## 3. Final Uninterrupted Verification Gate

| Check | Command | Result | Raw Log / Evidence |
|---|---|---|---|
| **Ruff lint** | `ruff check app ui demo tests` | **`All checks passed!`** (exit `0`) | Verified clean |
| **Ruff format** | `ruff format --check app ui demo tests` | **`149 files already formatted`** (exit `0`) | Verified clean |
| **Mypy types** | `mypy app` | **`Success: no issues found in 86 source files`** (exit `0`) | Verified clean |
| **Uninterrupted Pytest** | `pytest -m "not ollama" -q --cov=app --cov-report=term-missing` | **`150 passed, 0 failed, 1 deselected, 10 warnings in 201.33s (0:03:21)`**, **`89%` coverage (`9,161` stmts, `1,007` missed)** | [final_production_integration_pytest.log](raw_logs/final_production_integration_pytest.log) |
| **Dependency Audit** | `pip_audit --ignore-vuln CVE-2026-137940` | **`No known vulnerabilities found, 1 ignored`** (exit `0`) | `raw_logs/final_pip_audit.log` (gitignored `*.log`) |
| **Static Security** | `bandit -r app` | **`21,484` LOC, `0` skipped, `0` `#nosec`, `0` High, `0` Medium, `13` Low (all triaged FP)** | `raw_logs/final_bandit.log` (gitignored `*.log`) |

**Key per-module coverage highlights:** `app/ai/test_design.py` `92%`, `app/api/browser_routes.py` `97%`, `app/api/routes/ai_jobs.py` `94%`, `app/jobs/worker.py` `98%`, `app/jobs/queue.py` `98%`, `app/inspections/taxonomy.py` `99%`, `app/runners/screenshot_privacy.py` `97%`, `app/runners/auth_state_store.py` `99%`, `app/runners/contracts.py` `100%`, `app/services/cases.py` `97%`. Lower coverage persists in Playwright-driven modules (`browser.py` `45%`, `session_manager.py` `47%`, `site_crawler.py` `47%`, `ui_runner.py` `33%`) due to subprocess/greenlet browser execution paths.

**Warnings observed (`10`):**
- `1× StarletteDeprecationWarning`: `Using httpx with starlette.testclient is deprecated; install httpx2 instead.`
- `9× DeprecationWarning` (`pillow==13.0.0`): `Image.Image.getdata is deprecated and will be removed in Pillow 14 (2027-10-15). Use get_flattened_data instead.` in `tests/integration/test_screenshot_masking.py`.

---

## 4. Phase 8 — 5-Repetition Performance Comparison (Before vs After Lazy Imports)

Lazy-imported `openpyxl.Workbook` (`app/services/exports.py`) and `pypdf`/`python-docx` (`app/evidence/extractors.py`). Verified `eager_loaded_optional_deps`: `{"openpyxl": false, "pypdf": false, "docx": false}`.

- **Baseline source:** [independent_perf_benchmark.json](../../eval/independent_perf_benchmark.json) (host RAM `87%`, `6.71 / 7.65 GB`)
- **Post-integration source:** [post_integration_perf_benchmark.json](../../eval/post_integration_perf_benchmark.json) (host RAM **`92%`**, `7.04 / 7.65 GB`, `status=suspend`)

| Metric | Before Median (Min–Max) | After Median (Min–Max) | Delta |
|---|---:|---:|---:|
| **Cold `from app.main import create_app`** | `6444.73 ms` (`5059.37–6699.33`) | **`3091.57 ms`** (`2853.37–3572.42`) | **`−52.0%`** |
| **FastAPI lifespan startup (`/healthz` 200)** | `373.52 ms` (`176.40–509.60`) | **`233.99 ms`** (`182.11–297.10`) | **`−37.4%`** |
| **Python RSS after import** | `108.5 MB` (`61.7–108.6`) | **`86.0 MB`** (`85.9–86.2`) | **`−20.7%` (−22.5 MB)** |
| **Deterministic gen (5 holdout reqs / 25 cases)** | `0.94 ms` (`0.92–2.22`) | **`0.80 ms`** (`0.66–0.92`) | **`−14.9%`** |
| **Combined FastAPI + Streamlit startup** | `5.79 s` | `5.87 s` (1 capture run) | Unchanged (within noise) |

*Note: `-X importtime` profiler overhead itself measured `5547.8 ms` cumulative under `92%` host RAM pressure; wall-clock non-profiled cold import is `3.09 s` median.*

---

## 5. Phase 9 — Visually Inspected Real UI Screenshots

Captured against a running FastAPI + Streamlit instance with a disposable migrated SQLite DB (`AI_PROVIDER=disabled`, zero external sites, `STARTUP_READY_S=5.87`):

- [test_design.png](../screenshots/test_design.png) — Deterministic mode selected by default, Ollama marked `EXPERIMENTAL`, Hybrid mode, Testing Techniques, and Decision Table / Pairwise expander.
- [ui_text_checks.png](../screenshots/ui_text_checks.png) — Quick & Responsive Scan, Visual Baselines & Diff, and Rule Exceptions & Allowlist tabs.
- [findings.png](../screenshots/findings.png) — Findings Review Queue with explicit candidate-review disclaimer and status filter.
- [settings_health.png](../screenshots/settings_health.png) — **Truncation fixed** (`Host RAM: 90%`, `↑ 6.9/7.65 GB`, `Python RSS: 101.9 MB`, `Chromium RSS: 0.0 MB`, `0 proc(s)`, `Safeguard: SUSPEND`). *Minor cosmetic quirk spotted:* `Model: `` ` renders empty backticks when AI is disabled.
- [dashboard.png](../screenshots/dashboard.png) — `AI: DISABLED`, semantic red `RAM Status: SHUTDOWN (94% host used — scans blocked)`, safety rails, metrics, and guided 13-step checklist.

---

## 6. Remaining Honest Risks & Limitations

1. **`NFR-07` (Live Small-LLM Quality) remains `FAILED / EXPERIMENTAL`:** Historical `qwen2.5:1.5b` run scored `7/30` usable (`23.3%`). Live Ollama is unreachable in this environment; hybrid/Ollama live benchmarks remain `BLOCKED`.
2. **`CVE-2026-137940` (`pillow==13.0.0` `PIL.ImageMath`):** Ignored in `pip-audit` & CI because no upstream fix exists yet and `PIL.ImageMath` is never imported.
3. **`gitleaks` unavailable locally:** Secret scanning relies on repository review and `.gitignore` hygiene.
4. **GitHub Actions CI not yet run on this branch:** `feat/release-quality-hardening` is local only; CI & `docker-smoke.yml` must be verified after explicit approval to push.
5. **Screenshot & SSD privacy limits:** CSS selector masking cannot catch PII in canvas/images/plain text labels; `secure_delete_file()` cannot guarantee physical erasure on SSDs with wear leveling (BitLocker recommended).
6. **30-minute stability soak:** Not re-executed on this exact commit (historical `92c63d7` soak preserved in `eval/soak_30m_live_results.json`).
7. **Minor deprecation/UI polish:** `test_screenshot_masking.py` emits 9 Pillow 14 `getdata()` deprecation warnings; `StarletteDeprecationWarning` on `TestClient`; `Model: `` ` empty backticks in `Settings_Health` when AI is disabled.
8. **No external/company-site validation:** Only controlled local synthetic fixtures were used.

---

## 7. Honest Scoring Out of 10 (Updated Post-Integration)

| Dimension | Before (`1c67c14`) | Now | Evidence |
|---|---:|---:|---|
| **Architecture** | `8.0` | **`8.8 / 10`** | All 7 standalone modules wired into live API/worker/UI; lazy optional imports cleanly decoupled |
| **Security** | `7.0` | **`8.6 / 10`** | `183 → 0` actionable `pip-audit` advisories, blocking CI audit, Bandit `0` High/Med, SSRF/read-only/redaction intact. *Gap:* `gitleaks` unrun, 1 ignored upstream CVE |
| **Reliability** | `8.5` | **`8.7 / 10`** | `150/150` uninterrupted green, `89%` cov, bounded retries wired into worker. *Gap:* fresh 30-min soak not re-run |
| **Testing intelligence** | `6.5` | **`7.6 / 10`** | Deterministic EP/BVA/decision/state/pairwise now first-class in UI (`<1 ms`, `100%` traceability). *Gap:* live `qwen2.5:1.5b` still fails `NFR-07` |
| **Performance** | `7.5` | **`8.6 / 10`** | Cold import median `6444.73 → 3091.57 ms` (−52%), startup `373.52 → 233.99 ms` (−37%), RSS `108.5 → 86.0 MB` (−21%) |
| **Maintainability** | `8.5` | **`8.8 / 10`** | `ruff check` `0`, `ruff format` `149/149`, `mypy` `0` across `86` files. *Gap:* minor Pillow 14 / Starlette warnings |
| **UX** | `8.0` | **`8.5 / 10`** | Integrated Test Design/UI/Findings workflows, real verified screenshots, truncation fixed. *Gap:* minor `Model: `` ` cosmetic quirk |
| **DevOps** | `7.5` | **`8.0 / 10`** | Blocking `pip-audit` in CI, synced `1.2.0`, Docker/Codespaces ready. *Gap:* branch not yet pushed to verify GH Actions green |
| **Documentation** | `8.5` | **`9.0 / 10`** | Complete honest reports, updated `README`/`CHANGELOG`/`SECURITY`, verified screenshots & raw logs |
| **Release readiness** | `6.5` | **`8.2 / 10`** | **Ready for branch push & PR CI verification**; **not yet cleared to merge/tag `v1.2.0`** until GitHub Actions passes and human pilot runs complete |

---

## 8. Verdict & Next 3 Recommended Actions

- **Ready to push `feat/release-quality-hardening` for PR CI verification?** **YES** (pending explicit user approval).
- **Safe to merge/tag `v1.2.0` immediately?** **NO** — wait for GitHub Actions (`ci.yml` + `docker-smoke.yml`) green run, fix the minor `Model: `` ` + Pillow `get_flattened_data()` cleanup in a small polish commit if desired, and complete 3–5 real human pilot sessions.
- **Next 3 Actions:**
  1. Push `feat/release-quality-hardening` (with approval) and verify GitHub Actions passes including the now-blocking `pip-audit` step.
  2. Replace deprecated `Image.getdata()` with `get_flattened_data()` in `tests/integration/test_screenshot_masking.py` and render `(none)` instead of `` `` `` when `AI_PROVIDER=disabled` in `ui/pages/7_Settings_Health.py`.
  3. Run `gitleaks` in CI and log 3–5 real non-production pilot runs via the Pilot Comparison Dashboard.
