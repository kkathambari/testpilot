# TestPilot AI — Pilot Quality and Low-Memory Hardening Report

**Date:** 2026-12-27  
**Baseline Commit:** `92c63d7` (`pilot: 30-min soak results, security matrix, reconciliation & pilot docs`)  
**Alembic Revision:** `ae347fb4fadc` (forward-only migration from `09d1f585463f`)  
**Environment:** Windows x64, Python `3.12.13`, `7.65 GB` host RAM, `4` logical CPUs, Playwright Chromium, `AI_PROVIDER=disabled` default  
**Pilot Validation Status:** **Synthetic / local fixture only — NO external company-site validation has been performed.**

---

## 1. Summary of Changes (Objectives 1–7)

### Objective 1 — Weakest Detector Upgrades
- **`app/inspections/text_rules.py`**:
  - Added embedded stray symbol detection (e.g., `Customer|Profile`, `Tax\Code`).
  - Added trailing stray symbol detection (e.g., `Billing Portal$$`, `Export^`, `Notice!!!`) while excluding `#` followed by digits so legitimate identifiers (`Order #4021`, `Invoice #77812`, `Ticket #9901`) are not flagged.
  - Added inverted/erratic casing detection (e.g., `subMit`, `cANCEL`) with brand allowlist exemptions (`JavaScript`, `GitHub`, etc.).
  - Added a bounded high-confidence common English UI typo dictionary (`recieve`, `quantiy`, `verfiy`, `setings`, `ordr`, `dtails`, etc.).
  - Added enriched evidence metadata (`element_selector`, `rationale`, `expected_hint`, `confidence`, `repro_steps`).
- **`app/inspections/ui_rules.py` & `app/runners/ui_runner.py`**:
  - Expanded `PHASE3_SCAN_SCRIPT` clipping coverage to `span, p, label, h1, h2, h3, h4, li, td, th`.
  - Added vertical clipping detection (`overflow: hidden` with `scrollHeight > clientHeight + 4`).
  - Added overlapping sibling control detection (`layout.overlapping_elements`).
  - Added misaligned same-row control detection (`layout.misaligned_controls`).
  - Added `cssSelector()` emission on detected elements and enriched evidence fields.

### Objective 2 — Configurable Memory Safeguards & Default Offline Mode
- **`app/policy/memory.py`** *(new)*:
  - Implemented `MemorySnapshot`, `evaluate_memory_status()`, Windows `ctypes` telemetry (`GlobalMemoryStatusEx`, `CreateToolhelp32Snapshot`, `GetProcessMemoryInfo` with explicit 64-bit `restype`/`argtypes`), injectable `telemetry_override`, and `enforce_memory_safeguard()`.
  - Thresholds:
    - `warn_pct` (default `85%`): returns warning message, allows operation.
    - `suspend_pct` (default `90%`): blocks new scans with HTTP `429` (`memory_suspended`).
    - `shutdown_pct` (default `95%`): invokes `on_shutdown` (closing active Chromium sessions via `session_manager.stop_all`) and raises HTTP `429` (`memory_shutdown`).
- **`app/config.py` & `.env.example`**:
  - Changed default `ai_provider` to `"disabled"`.
  - Added `memory_safeguards_enabled=True`, `memory_warn_pct=85`, `memory_suspend_pct=90`, `memory_shutdown_pct=95`.
- **`app/api/routes.py` & `ui/pages/7_Settings_Health.py`**:
  - Exposed live `memory` telemetry (`total_gb`, `used_gb`, `avail_gb`, `used_pct`, `python_rss_mb`, `chromium_rss_mb`, `chromium_procs`, `status`, `thresholds`, `message`) on `GET /api/v1/health` and displayed it in Settings / Health.
- **`app/services/browser_service.py` & `app/services/inspections_service.py`**:
  - Enforced `enforce_memory_safeguard()` before `scan_live_session_page` and `run_project_ui_scan`.

### Objective 3 — Improved Finding Evidence
- Extended `Finding` model (`app/db/models.py`) and migration `ae347fb4fadc_pilot_hardening_finding_evidence_and_.py` (with SQLite-safe `server_default=''` / `'[]'`) with:
  - `rationale`
  - `element_selector`
  - `repro_steps_json`
- Exposed all 7 evidence fields (`expected`, `actual`, `rationale`, `element_selector`, `evidence_key` / screenshot ref, `confidence_label`, `repro_steps`) in `GET /findings`, `GET /findings/inbox`, and `ui/pages/10_Findings.py`.

### Objective 4 — Explicit Review Statuses
- Added `FALSE_POSITIVE` to `VALID_FINDING_STATUSES` in `app/services/browser_service.py` alongside `NEW`, `CONFIRMED`, and `NEEDS_CLARIFICATION`.
- Added `FALSE_POSITIVE` filtering and review controls in `ui/pages/10_Findings.py`.

### Objective 5 — Pilot Comparison Dashboard
- Added `PilotComparisonEntry` (`pilot_comparison_entries` table) in `app/db/models.py` and migration `ae347fb4fadc`.
- Added `record_pilot_comparison()` and `get_pilot_comparison_dashboard()` in `app/services/reporting_service.py`.
- Exposed `GET` and `POST /api/v1/projects/{project_id}/pilot/comparisons` in `app/api/reporting_routes.py`.
- Added the **"Pilot Comparison"** dashboard tab in `ui/pages/14_Reports_and_Workspace.py` tracking manual duration, assisted duration, confirmed defects, false positives, defects missed, time saved, and findings requiring review.

### Objective 6 — Separate Frozen Evaluation Dataset
- Created `scripts/run_pilot_hardening_eval.py` with **34 brand-new scenarios** (`eval/pilot_hardening_frozen_dataset.json`, `eval/pilot_hardening_frozen_results.json`), separate from all prior benchmarks and the blind holdout.
- Recorded SHA-256 hashes of all rule files prior to evaluation and applied **zero post-hoc tuning**.

### Objective 7 — Preserved Controls
- `AI_PROVIDER=disabled` is now the default; experimental AI test generation (`NFR-07`) remains **FAILED / EXPERIMENTAL** and disabled by default.
- Scope restrictions, human approval requirements, atomic single-use approval consumption, secret redaction, and project isolation remain intact and regression-tested.

---

## 2. Separate Frozen Evaluation Results

- **Executed UTC:** `2026-12-27T15:19:10.798612+00:00`
- **Dataset:** `eval/pilot_hardening_frozen_dataset.json` (`34` scenarios)
- **Results:** `eval/pilot_hardening_frozen_results.json`

### Frozen Rule File SHA-256 Hashes
| File | SHA-256 |
|---|---|
| `app/inspections/__init__.py` | `8f836a2583fcca9095d052cc9220b4b47f6887c5600ef5cbfefa2b314ad65068` |
| `app/inspections/api_assertions.py` | `ef191edfda99b795168e20999133c8e8afbf1deb4b5e034fd9069196e5dce8b2` |
| `app/inspections/input_cases.py` | `1eb476ff0be653d2a07a846413f7691291426a22cd69abbdfc70f5bb85b07cfb` |
| `app/inspections/text_rules.py` | `8d36836ed334672c36efdcc6355ef2b7676c222e6e862955de4f374b03562f17` |
| `app/inspections/ui_rules.py` | `4f3be578f4f7737dd6dd2c8ed36a15524b4ae2f5982507e83c7bebfd1a173306` |
| `app/inspections/visual_diff.py` | `4500a4b2114157bfc8bf68d1eb0162259e41b306c6d98725a43b6cb8ff1cef78` |
| `app/runners/ui_runner.py` | `def1b349d938eb8376b20589ffede926aed8ce015f905728412497fedf87eda1` |

### Per-Category Metrics
| Category | TP | FP | FN | TN | Precision | Recall | F1 | Target |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `extra_missing_chars` | 10 | 0 | 0 | 2 | 100.0% | 100.0% | 100.0% | Recall >= 85% (**PASS**) |
| `text_inconsistency` | 5 | 0 | 0 | 3 | 100.0% | 100.0% | 100.0% | Recall >= 85% (**PASS**) |
| `ui_clip_align` | 8 | 0 | 1 | 2 | 100.0% | 88.9% | 94.1% | Recall >= 85% (**PASS**) |
| `api` | 2 | 0 | 0 | 1 | 100.0% | 100.0% | 100.0% | Reference sanity check |
| **Overall** | **25** | **0** | **1** | **8** | **100.0%** | **96.2%** | **98.1%** | Precision >= 95% (**PASS**) |

### Documented False Negative (Not Re-Tuned)
- **`UI-04` (`ui_clip_align`, "Horizontally clipped div"):** Marked `FN` in the frozen run because the evaluation check (`scripts/run_pilot_hardening_eval.py`) asserted `"clip-h"` inside `title + actual`, whereas `cssSelector()` emits `"div"` (stored in `element_selector`) when an element has no `id`, `data-testid`, or `name`. The frozen result file was intentionally left unmodified and un-tuned.

---

## 3. Regression, Security, Memory & Static Checks

- **Ruff** (`app ui demo tests scripts`, `--ignore E501,UP047`): **`All checks passed!`**
- **mypy** (`app`): **`Success: no issues found in 64 source files`**
- **Full regression suite** (`docs/phase_acceptance/pilot_hardening_pytest.log`, git-ignored local log):
  - **`84 passed, 1 failed, 1 deselected, 1 warning in 149.71s`**
  - Total coverage: **`88%`** (`7,006` statements, `829` missed)
  - The **sole failure** was `test_pilot_security_matrix.py::test_pilot_redaction_isolation_and_scope_matrix` receiving **HTTP `429 memory_suspended`** (`"Host RAM at 94% (>= 90% suspend threshold). New scans suspended until memory drops below threshold."`) — confirming the real Windows memory safeguard fired live on the `7.65 GB` host.
- **Targeted re-run** (after setting `memory_safeguards_enabled=False` strictly inside the isolated fixture settings for `test_pilot_security_matrix.py` and `test_security_hardening.py`; production default remains `True`):
  - `test_pilot_security_matrix.py`, `test_security_hardening.py`, `test_memory_safeguards.py`, `test_pilot_hardening.py`: **`8 passed, 1 warning in 17.27s`**.
  - Note: `test_phase3_ui_e2e.py` and `test_phase6_agent_e2e.py` also set `memory_safeguards_enabled=False` in their test fixtures so deterministic CI/dev runs on a `91–94%` utilized host are not interrupted by real host RAM spikes.

---

## 4. Acceptance Criteria Checklist

| Criterion | Status | Evidence |
|---|---|---|
| No regression in existing security tests | **PASS** | `test_pilot_security_matrix.py` and `test_security_hardening.py` passed (`8/8` targeted suite); full suite `84/85` with only live `94%` RAM safeguard firing before fixture flag update |
| Extra/missing character recall >= 85% | **PASS** | `10/10` TP, `0` FP (`100.0%` P / `100.0%` R) on frozen dataset |
| Text and UI defect recall >= 85% | **PASS** | `text_inconsistency`: `5/5` (`100.0%` R); `ui_clip_align`: `8/9` (`88.9%` R) on frozen dataset |
| Overall precision >= 95% | **PASS** | `25/25` TP, `0` FP (`100.0%` P) on frozen dataset |
| Memory safeguard tests pass | **PASS** | `tests/unit/test_memory_safeguards.py` (`4/4` mocked thresholds `ok`/`85%`/`90%`/`95%` + `on_shutdown` + live `94%` firing observed) |
| All benchmark failures & limitations documented | **PASS** | `UI-04` and all limitations listed below |
| No claims of company-site validation without authorized pilot | **PASS** | Explicitly synthetic/local fixture validation only |

---

## 5. Honest Limitations

1. **No external company-site validation yet:** All checks and frozen evaluations were executed against local synthetic fixtures on `127.0.0.1`. Do not treat this as validated on a real workplace AUT until an authorized pilot completes.
2. **Experimental AI generation (`NFR-07`) remains FAILED / EXPERIMENTAL:** `AI_PROVIDER=disabled` is the default. Free-form AI test case generation previously scored `7/30` usable on `qwen2.5:1.5b` and is not required for deterministic website/UI/API QA.
3. **`cssSelector()` omits CSS class names:** Elements without `id`, `data-testid`, or `name` emit bare tag names (e.g., `"div"`), which caused the `UI-04` assertion mismatch in the frozen eval and can be less specific for manual reproduction on dense DOMs.
4. **Bounded typo dictionary:** The common English UI typo detector covers a curated high-confidence list to preserve high precision (`100%` in the frozen eval); it is **not** a full dictionary spellchecker.
5. **Plaintext tokens in screenshots:** Redaction covers text logs, headers, cookies, and session state, but if an AUT visually renders a secret or token directly on screen, a captured PNG screenshot will still contain those pixels.
6. **Low free RAM on 8 GB Windows hosts:** The development host frequently sits at `86–94%` RAM from OS/IDE overhead alone, which can trigger `warning` (`85%`) or `suspend` (`90%`) safeguards during real scans when other desktop apps are open.
7. **Database encryption:** SQLite is not encrypted at rest by default; rely on OS user directory protection and BitLocker/disk encryption on pilot machines.
