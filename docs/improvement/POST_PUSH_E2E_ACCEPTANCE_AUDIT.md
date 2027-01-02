# Post-Push End-to-End Acceptance Audit — TestPilot AI

**Date:** 2026-12-31
**Audited Branch & Commit:** `feat/release-quality-hardening` @ `9137ee64edf48b2bd9ed1db726d750fb54fdfecc`
**Version Note:** `v1.0.0` (`207cb9d`) and `v1.1.0` (`f4e8fc5`) are already tagged on `origin`. This branch prepares **`v1.2.0`** (no `v1.2.0` tag exists; no merge, tag, or deploy was performed).
**Host Environment:** Windows x64 (`10.0.26300`), Python `3.12.13`, `7.65 GB` RAM (idle baseline `86–92%`), `42.23 GB` free on `E:`, `31.76 GB` free on `C:`, Ollama `v0.20.4` (`qwen2.5:1.5b`, `llama3.2:1b`, `qwen3:4b-instruct-2507-q4_K_M`, `deepseek-coder:latest`). `gh` and `docker` are not installed locally.

---

## 1. Remote Branch & CI Workflow Verification

| Check | Result | Evidence |
|---|---|---|
| Remote branch `origin/feat/release-quality-hardening` | **VERIFIED** | `git ls-remote`: `9137ee64edf48b2bd9ed1db726d750fb54fdfecc` |
| Remote tags | **VERIFIED** | `v1.0.0` (`207cb9d`), `v1.1.0` (`f4e8fc5`); `v1.2.0` absent |
| Pull requests on GitHub | **NONE (`0`)** | `GET /repos/kkathambari/testpilot/pulls?state=all` → `[]` |
| Remote CI runs on `feat/release-quality-hardening` | **FAILED / NOT TRIGGERED (`0`)** | `TestPilot CI` (`.github/workflows/ci.yml`) has **never executed remotely**. Both `ci.yml` and `docker-smoke.yml` only trigger on `push: ["main"]`, `pull_request: ["main"]`, or `workflow_dispatch`. |
| Last remote CI run (on `main`) | `success` | `Docker Smoke Test` on `b8927e8` (`2026-12-29T04:54:16Z`) — [run #52452244546](https://github.com/kkathambari/testpilot/actions/runs/52452244546) |

**Critical implication:** Even if a PR is opened today, **`TestPilot CI` WILL FAIL** due to defects **D-01** and **D-02** caught in the clean-environment test run below.

---

## 2. Clean-Environment Complete Test Suite

Executed from an isolated `git archive HEAD` extraction into a temporary directory with zero `.env` and zero existing `data/testpilot.db`, using the **exact same env vars as `.github/workflows/ci.yml`** (`AI_PROVIDER=disabled`, `ENABLE_BROWSER=true`, `ENABLE_UI_CHECKS=true`, `ENABLE_API_LAB=true`, `ENABLE_REPORTING=true`, `ENABLE_AGENT=true`, `MEMORY_SAFEGUARDS_ENABLED=false`).

- **Alembic `upgrade head`:** **`PASS` (`exit 0`, revision `ae347fb4fadc`)**
- **DB integrity check:** **`PRAGMA integrity_check = [('ok',)]`**, **`PRAGMA foreign_key_check = []`**
- **Pytest (`-m "not ollama" -q --cov=app`):** **`FAILED` — `2 failed, 148 passed, 1 deselected, 10 warnings in 228.34s` (`89%` coverage, `9,161` stmts)**
- **Raw log:** [post_push_clean_pytest.log](raw_logs/post_push_clean_pytest.log)
- **Failures (both reproduced CI env-leak bugs):**
  1. `tests/unit/test_memory_safeguards.py::test_default_ai_provider_is_disabled_and_thresholds_configured` — `AssertionError: assert False is True` (`MEMORY_SAFEGUARDS_ENABLED=false` leaked from `os.environ`).
  2. `tests/unit/test_srs_v2_phase1.py::test_p1_08_capabilities_expose_experimental_status` — `AssertionError: assert True is False` (`ENABLE_BROWSER=true` leaked from `os.environ` despite `_env_file=None`, because `pydantic-settings` still reads process env vars).

---

## 3. Full FastAPI + Streamlit End-to-End Audit (Faulty Local Demo App)

Executed via disposable migrated SQLite DB + deliberately faulty `demo/sample_qa_site/app.py` (`mode=flawed`) plus custom `/a11y-flawed` route (missing `lang`, missing `alt`, unlabeled input, empty button, duplicate `id="dup-btn"`, skipped heading `h1 → h4`) and canary secret `TP-CANARY-AUDIT-SECRET-9876543210-XYZZY`.

- **Artifact:** [post_push_e2e_audit.json](../../eval/post_push_e2e_audit.json) (`exit 0`, combined startup **`3.2 s`**)

| Stage | Result | Actual Output |
|---|---|---|
| Health & Safety Rails | **PASS** | `api_status=ok`, `db_integrity_ok=true`, `telemetry_enabled=false`, `production_allowed=false`, `provider=disabled` |
| Project, Env & Requirement | **PASS** | `AUD` + isolated `ISO` created; `Faulty Local AUT` configured read-only |
| Deterministic Test Design | **PASS** | `8` preview cases, `4` decision rows, `4` pairwise rows, `3` drafts saved, `1` approved |
| Browser UI, Text & A11y Scan | **PASS** | `24` scan findings (`8` `a11y.*` across 6 rules: `missing_lang`, `img_missing_alt`, `missing_accessible_name`, `missing_label`, `heading_level_skip`, `duplicate_id`; `layout.*`; `text.*`), `4` taxonomy categories, WCAG disclaimer present |
| API Lab (single-use approval) | **PASS** | All `4` requests ran via `/approve` → `/run`: `API-001` missing `id` (`FAIL`), `API-002` HTTP 500 (`FAIL`), `API-003` invalid JSON (`FAIL`), `API-004` external redirect (`BLOCKED · runner_or_scope`) |
| Evidence Privacy | **PASS** | Privacy warning returned, manual mask applied, `secure_delete_file` deleted masked copy (`deleted=true`), SSD caveat present |
| Canary Secret Redaction | **PASS** | Leaked in SQLite/WAL: **`false`** · CSV: **`false`** · XLSX XML: **`false`** · API log: **`false`** (`BUG-002` renders as `Bearer [REDACTED_TOKEN]`) |
| Auth & Isolation | **PASS** | Cross-project access: **`404`** · Unauthenticated access: **`401`** |
| Streamlit UI (no page errors) | **PASS** | `7` screenshots captured, `0` JS `pageerror`s |
| DB Consistency | **PASS** | `integrity_check: [['ok']]`, `foreign_key_check: []` (`projects=2, requirements=1, test_cases=3, findings=28, bugs=2, export_records=2, api_requests=4, api_runs=4`) |

### Genuine Visually Inspected Screenshots
- [01_dashboard.png](audit_screenshots/01_dashboard.png) — `AUD` metrics (`1` req, `1` approved, `2` draft, `2` bugs), amber `RAM Status: SUSPEND (88% host used)`, safety rails, recent activity.
- [02_test_design.png](audit_screenshots/02_test_design.png) — Deterministic mode default, Ollama labeled `EXPERIMENTAL`, Hybrid mode, Decision Table & Pairwise expander.
- [03_ui_text_checks.png](audit_screenshots/03_ui_text_checks.png) — Quick & Responsive Scan, Visual Baselines & Diff, Rule Exceptions & Allowlist tabs.
- [04_findings_populated.png](audit_screenshots/04_findings_populated.png) — Populated `28`-item queue distinguishing `assertion_failure`, `runner_or_scope`, `accessibility_finding`, `layout_candidate`, and `observed_anomaly`.
- [05_api_lab.png](audit_screenshots/05_api_lab.png) — API Request Draft form + Import/Sync (Postman & OpenAPI) + Run History tabs.
- [06_bugs_redacted.png](audit_screenshots/06_bugs_redacted.png) — `Saved Bugs & Export` showing `[DRAFT] BUG-002 — Auth error leaked token Bearer [REDACTED_TOKEN] · High / P1`.
- [07_settings_health.png](audit_screenshots/07_settings_health.png) — Diagnostics showing `ae347fb4fadc`, `low_memory`, `Host RAM: 92%`, `SHUTDOWN`, `Model: `` `.

---

## 4. Fresh 30-Case Live Ollama Benchmark (`qwen2.5:1.5b`, `v3.1`) vs Phase 1B Baseline (`v3.0`)

Executed live against `eval/phase1b_dataset.json` (`5` requirements × `3` batches × `2` cases = `30` target) using `OllamaProvider` + `GENERATE_CASES_SYSTEM_PROMPT` (`v3.1`, domain-neutral) + `TestCaseGenerationOutput` + `check_case_consistency()`. Raw output: [post_push_ollama_30_results.json](../../eval/post_push_ollama_30_results.json).

| Metric | Phase 1 Baseline (`v2`) | Phase 1B (`v3.0`) | **Fresh Run (`v3.1`, Today)** | Change (`v3.0 → v3.1`) |
|---|---:|---:|---:|---|
| Model | `qwen2.5:1.5b` | `qwen2.5:1.5b` | `qwen2.5:1.5b` | Same |
| Cases returned / target | `30 / 30` | `23 / 30` | **`28 / 30`** | **`+5` cases** |
| Cross-module bleed cases | `0` | `7` | **`0`** | **`-7` (eliminated!)** |
| Traceability | `10.0%` | `100.0%` | **`100.0%`** | Maintained |
| Schema valid (all batches) | `100.0%` | `90.0%` | **`93.3%`** (`14/15` ok, `0` invalid) | **`+3.3 pp`** |
| Timeouts | `0` | `1` | `1` (`REQ-001 B1` cold start `120.04s`) | Unchanged |
| Severe `BLOCKED` contradictions | `3` | `0` | **`2`** (`REQ-001`, `REQ-003` `privacy_email_disclosure`) | **`+2` (caught by guard)** |
| Quality / usable score | `68.3` (`15/30`, manual) | `66.6` (`7/30`, manual) | `92.1` (`26/30`, *automated rubric only*) | **Not directly comparable** |
| Total wall time | `976.19 s` | `1319.14 s` | **`1091.16 s`** | **`−17.3%`** |
| **`NFR-07` Verdict** | `FAIL` | `FAIL` | **`FAIL`** | **Still `EXPERIMENTAL`** |

**Honest quality caveat:** Do **not** equate the automated rubric (`92.1/100`) with Phase 1B's human grading (`66.6/100`). Spot inspection of live outputs confirms **2 genuine severe privacy contradictions** (`REQ-001`: *"identifies an non-existent email address and redirects"*; `REQ-003`: *"handles boundary value scenarios where an email either exists or does not exist"*) and **vague/mislabeled outputs** (`REQ-004`: `"Negative Scenario: Invalid Keyword Search"` tagged `type="validation"`, `input="keyword=Invalid"`, `"displaying appropriate messages"` without testing boundaries `0/1/100/101`). `qwen2.5:1.5b` still belongs strictly behind `EXPERIMENTAL` status with mandatory human review.

---

## 5. Verified 30-Minute Persistent-Browser Stability Soak

Executed live against `demo/sample_qa_site/app.py` with `AI_PROVIDER=disabled`, `MEMORY_PROFILE=custom` (`93/96/98`, emergency cleanup enforced), and **strict HTTP `200` assertions** on every `/navigate`, `/capture-current`, and `/scan-current` call. Artifact: [post_push_soak_30m_results.json](../../eval/post_push_soak_30m_results.json).

*(Pre-soak validation also proved real memory safeguards fire live on this 7.65 GB host: `low_memory` `92%` shutdown returned `429 memory_shutdown` and cleanly closed Chromium; `standard` `90%` suspend returned `429 memory_suspended` at `92%`.)*

| Metric | Historical Soak (`92c63d7`) | **Post-Push Soak (`9137ee6`, Today)** |
|---|---:|---:|
| Duration / cycles completed | `30m` / `172` cycles | **`30m06s` (`1806.14 s`) / `171` cycles** |
| Avg / P95 cycle latency | — | **`634.2 ms` / `748.0 ms`** |
| Avg / P95 scan latency | — | **`161.9 ms` / `203.0 ms`** |
| Python CPU time (30 min) | — | **`51.19 s`** (`~2.8%` of 1 core) |
| Python RSS (start → peak → last) | `136.4 → 37.8 MB` | **`110.9 → 120.3 → 113.5 MB`** (`−0.039 MB/cycle`, **no leak**) |
| Chromium RSS (`4` procs, first → peak → last) | `210.4 → 213.4 → 118.2 MB` | **`216.5 → 217.3 → 156.1 MB`** (**no leak**) |
| After browser close (`stop_and_settle_ms: 2265 ms`) | `0.0 MB` / `0` procs | **`0.0 MB` / `0` procs** |
| Host RAM (start → peak → after close) | `90%` peak | **`86%` → `94%` (`0.44 GB` free) → `87%` (`0.94 GB` free)** |

---

## 6. Manual Tester Usability Assessment

- **Strengths:** Clean grouped 15-page sidebar; zero jargon on Findings badges (`assertion_failure`, `runner_or_scope`, `accessibility_finding`); deterministic test design works instantaneously without Ollama; redacted tokens render cleanly (`[REDACTED_TOKEN]`); real-time semantic RAM status banners prevent silent OOM crashes.
- **Friction observed:**
  - `5_Bugs.py` lands on `AI-Assisted Draft` even when `AI_PROVIDER=disabled`, adding an unnecessary click on every manual bug entry.
  - On 8 GB hosts already sitting at `88–92%` RAM, `low_memory` (`85%` suspend / `92%` shutdown) blocks normal scans frequently, and Streamlit multipage navigation occasionally shows loading skeletons for `>3 s`.
  - Newly created projects can become the auto-selected project if a tester didn't explicitly pick one in session state.
  - `7_Settings_Health.py` displays empty backticks `Model: `` ` when AI is disabled.

---

## 7. Confirmed Defect Register

| ID | Severity | Location | Reproduction & Root Cause |
|---|---|---|---|
| **D-01** | **HIGH (CI Blocker)** | `tests/unit/test_memory_safeguards.py:12` | Run pytest with `MEMORY_SAFEGUARDS_ENABLED=false` (as `.github/workflows/ci.yml:21` does). `Settings()` reads `os.environ`, failing `assert cfg.memory_safeguards_enabled is True`. |
| **D-02** | **HIGH (CI Blocker)** | `tests/unit/test_srs_v2_phase1.py:143` | Run pytest with `ENABLE_BROWSER=true` (as `.github/workflows/ci.yml:17` does). `_env_file=None` does not clear `os.environ`, failing `assert caps["phase_2_browser"] is False`. |
| **D-03** | **HIGH (CI Gap)** | `.github/workflows/ci.yml`, `docker-smoke.yml` | Push any non-`main` branch without opening a PR — neither workflow triggers, so `TestPilot CI` has **never run on GitHub Actions**. |
| **D-04** | **MEDIUM** | `scripts/run_stability_soak.py:114,136` & `app/policy/memory.py:196` | Run `PYTHONPATH=. python scripts/run_stability_soak.py`. `app/policy/memory.py` mutates global `ctypes.windll.psapi` / `kernel32` `argtypes`, causing `ctypes.ArgumentError` on soak's `_PMC` and `_PROCESSENTRY32W`. Fix: use `ctypes.WinDLL("psapi")` / `ctypes.c_void_p`. |
| **D-05** | **MEDIUM** | `scripts/run_stability_soak.py:264-271` | Run soak when host RAM hits `suspend`/`shutdown`. Script never checks `status_code == 200`, silently logging `429` error responses as `15 ms` "cycles" with `0` Chromium procs! |
| **D-06** | **MEDIUM** | `scripts/run_stability_soak.py:28` | Run `python scripts/run_stability_soak.py` without `PYTHONPATH=.` → crashes with `ModuleNotFoundError: No module named 'app'`. |
| **D-07** | **MEDIUM** | `eval/post_push_ollama_30_results.json` (`qwen2.5:1.5b`) | Live `v3.1` run still produced `2` `privacy_email_disclosure` contradictions, `1` cold-start `120s` timeout, and vague assertions (`REQ-004`). `NFR-07` remains `FAIL`. |
| **D-08** | **LOW** | `ui/pages/5_Bugs.py:24` | Open `Bugs` with `AI_PROVIDER=disabled` → lands on `AI-Assisted Draft` tab instead of `Manual Bug Entry` / `Saved Bugs & Export`. |
| **D-09** | **LOW** | `app/inspections/taxonomy.py` / `ui_rules.py` | `FND-019` (`Input missing accessible label: 'email_no_label'`) is classified as `layout_candidate` instead of `accessibility_finding`. |
| **D-10** | **LOW** | `ui/pages/7_Settings_Health.py:94` & `app/policy/memory.py` | Shows `Model: `` ` when `AI_PROVIDER=disabled`; shows `"Active browser session closed gracefully"` even when `MEMORY_SAFEGUARDS_ENABLED=false` (monitoring-only display). |
| **D-11** | **LOW** | `tests/integration/test_screenshot_masking.py:88,206,222` | `9×` Pillow 14 `DeprecationWarning` (`Image.getdata()` → `get_flattened_data()`) + `1× StarletteDeprecationWarning` (`httpx2`). |

---

## 8. Remaining Blockers & Honest Release Readiness Score

### Blockers Before Merging / Tagging `v1.2.0`
1. Fix **D-01** and **D-02** (isolate `os.environ` via `monkeypatch.delenv` in those two unit tests) so `TestPilot CI` passes reliably.
2. Open a Pull Request from `feat/release-quality-hardening` → `main` and confirm **both** `TestPilot CI` (including blocking `pip-audit`) and `Docker Smoke Test` pass **green on GitHub Actions** (**D-03**).
3. Track `CVE-2026-137940` (`pillow==13.0.0` `PIL.ImageMath`, unused) and install/run `gitleaks` in CI.
4. Keep live Ollama test generation labeled **`EXPERIMENTAL`** until a larger/better model meets `NFR-07` (**D-07**).

### Release Readiness Score (Post-Push Audit): **`7.8 / 10`**
*(Lowered slightly from the pre-push `8.2 / 10` estimate because this live audit uncovered **2 real CI-breaking unit tests (`D-01`, `D-02`)**, zero remote CI execution (`D-03`), and the `run_stability_soak.py` `ctypes` / silent-`429` bugs (`D-04`, `D-05`). Meanwhile, core runtime security, redaction, E2E workflows, browser cleanup, DB integrity, and the real 30-min soak all performed strongly!)*

### Prioritized Fixes Before `v1.2.0`
1. **P0 — Fix D-01 & D-02 + open PR to run remote CI (`D-03`):** Use `monkeypatch.delenv` in `test_memory_safeguards.py` and `test_srs_v2_phase1.py`, push, open PR to `main`, and verify `TestPilot CI` + `Docker Smoke Test` go green.
2. **P1 — Fix D-04, D-05, D-06:** Switch `app/policy/memory.py` and `scripts/run_stability_soak.py` to isolated `ctypes.WinDLL(...)` / `ctypes.c_void_p`, assert `status_code == 200` on every soak cycle, and add `sys.path` bootstrapping.
3. **P2 — Polish D-08, D-09, D-10, D-11:** Default `5_Bugs.py` to `Manual Bug Entry` when AI is disabled, reclassify missing-label findings to `accessibility_finding`, clean up `Model: (none)` in `7_Settings_Health.py`, and replace `Image.getdata()` with `get_flattened_data()`.
4. **P3 — Pilot validation:** Log 3–5 real non-production pilot runs via the Pilot Comparison Dashboard and add `gitleaks` to CI.
