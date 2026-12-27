# TestPilot AI — Final Pilot Acceptance Correction Report

**Date:** 2026-12-27  
**Baseline Commit:** `8bd95bb` (`pilot-hardening: detector upgrades, memory safeguards, evidence/statuses, pilot dashboard & frozen eval`)  
**Alembic Revision:** `ae347fb4fadc` (verified upgrade/rollback/re-upgrade on disposable DB)  
**Environment:** Windows x64, Python `3.12.13`, `7.65 GB` host RAM, `4` logical CPUs, Playwright Chromium, `AI_PROVIDER=disabled` default  
**Pilot Status:** **Synthetic / local fixture acceptance only — NO external company-site validation has been performed.**

---

## 1. UI-04 Root-Cause Investigation & Selector Upgrade

### Finding: Evaluation Assertion Failure (NOT a Detector Failure)
Empirical replay against `/eval/ui` at `1440x900` proved that the detector **did** catch `UI-04` (`layout.clipped_content`):
```text
layout.clipped_content | div | Clipped/truncated horizontal content at 1440x900: 'Truncated horizontal menu label item' | scrollWidth=263px > clientWidth=70px (div).
```
The original evaluation script (`scripts/run_pilot_hardening_eval.py`) checked `"clip-h" in (title + actual)`, which failed because the prior `cssSelector()` emitted bare `"div"` when `id`/`data-testid`/`name` were absent.

### Fixes Implemented
- **Upgraded `cssSelector()` in [ui_runner.py](file:///e:/Test%20pilot/app/runners/ui_runner.py):**
  - Priority order: unique `#id` → unique `[data-testid=...]` → unique `tag[name=...]` → unique `tag.class1.class2` (sanitized valid CSS tokens) → minimal unique ancestor path using `:nth-of-type(n)` where needed.
  - Verified live via Playwright `page.locator(sel).count() == 1` for **7/7** detected `1440x900` UI findings.
- **Exposed enriched finding fields in [inspections_service.py](file:///e:/Test%20pilot/app/services/inspections_service.py):**
  - Added `element_selector`, `rationale`, `expected`, and `confidence` to `text_findings` and `layout_findings` returned by `run_project_ui_scan` so evaluators match by stable `rule_id` and verify the affected element separately.

---

## 2. Corrected Frozen Benchmark (Transparent Side-by-Side)

- **Original frozen artifacts preserved untouched:**
  - `eval/pilot_hardening_frozen_dataset.json`
  - `eval/pilot_hardening_frozen_results.json`
- **Corrected evaluation artifacts:**
  - `scripts/run_pilot_hardening_eval_corrected.py`
  - `eval/pilot_hardening_corrected_dataset.json`
  - `eval/pilot_hardening_corrected_results.json`
- **Scenarios removed:** `0` (`34/34` preserved)
- **Targets lowered:** `false` (all targets identical: `extra_missing_chars >= 85%`, `text_inconsistency >= 85%`, `ui_clip_align >= 85%`, overall `precision >= 95%`)
- **Evaluation change note:** Matched findings using **stable `rule_id`** and verified the affected element separately via unique `element_selector`. Note that during the first run of the corrected script, `EX-01` (`Billing Portal$$`) exposed a rule-ID typo in the new script (`text.stray_symbol` instead of the rule actually emitted by `text_rules.py`, `text.repeated_punctuation`); correcting that script expectation required zero changes to `text_rules.py`.

### Side-by-Side Summary
| Category | Original Frozen (`8bd95bb`) | Corrected (`rule_id` + unique selector) | Target | Status |
|---|---:|---:|---|---|
| `extra_missing_chars` | `10 TP, 0 FP, 0 FN, 2 TN` (100.0% P / 100.0% R) | `10 TP, 0 FP, 0 FN, 2 TN` (100.0% P / 100.0% R) | R >= 85% | **PASS** |
| `text_inconsistency` | `5 TP, 0 FP, 0 FN, 3 TN` (100.0% P / 100.0% R) | `5 TP, 0 FP, 0 FN, 3 TN` (100.0% P / 100.0% R) | R >= 85% | **PASS** |
| `ui_clip_align` | `8 TP, 0 FP, 1 FN, 2 TN` (100.0% P / 88.9% R) | `9 TP, 0 FP, 0 FN, 2 TN` (100.0% P / 100.0% R) | R >= 85% | **PASS** |
| `api` | `2 TP, 0 FP, 0 FN, 1 TN` (100.0% P / 100.0% R) | `2 TP, 0 FP, 0 FN, 1 TN` (100.0% P / 100.0% R) | Sanity | **PASS** |
| **Overall** | **`25 TP, 0 FP, 1 FN, 8 TN` (100.0% P / 96.2% R / 98.1% F1)** | **`26 TP, 0 FP, 0 FN, 8 TN` (100.0% P / 100.0% R / 100.0% F1)** | **P >= 95%** | **PASS** |

### Verified Unique Selectors (`1440x900`)
| Selector | Match Count |
|---|---:|
| `div.clip-h` | `1` |
| `div.ov-wrap > button:nth-of-type(1)` | `1` |
| `div.row-mis > button:nth-of-type(1)` | `1` |
| `img` | `1` |
| `input[name="gst_id"]` | `1` |
| `p.clip-vert` | `1` |
| `span.clip-span` | `1` |

### Rule File SHA-256 Verification
All detection rule files (`app/inspections/*.py`) are **byte-for-byte identical** to `8bd95bb`:
- `app/inspections/text_rules.py`: `8d36836ed334672c36efdcc6355ef2b7676c222e6e862955de4f374b03562f17`
- `app/inspections/ui_rules.py`: `4f3be578f4f7737dd6dd2c8ed36a15524b4ae2f5982507e83c7bebfd1a173306`
- `app/inspections/input_cases.py`: `1eb476ff0be653d2a07a846413f7691291426a22cd69abbdfc70f5bb85b07cfb`
- `app/inspections/visual_diff.py`: `4500a4b2114157bfc8bf68d1eb0162259e41b306c6d98725a43b6cb8ff1cef78`
- `app/inspections/api_assertions.py`: `ef191edfda99b795168e20999133c8e8afbf1deb4b5e034fd9069196e5dce8b2`
- `app/runners/ui_runner.py` *(updated for unique `cssSelector()` + screenshot masking)*: `41cd6ef5674fdd111cd741956e2414a9a7da1f0c4827d44494498a5bae0fc422`

---

## 3. Clean-Environment Full Regression Suite & Static Checks

Executed with cleared ambient `MEMORY_*` / `AI_*` / `ENABLE_*` / `SCREENSHOT_MASK_SENSITIVE` env vars and an isolated temporary `DATA_DIR`.

- **Raw log (local git-ignored):** `docs/phase_acceptance/final_pilot_correction_pytest.log`
- **Total collected:** `90` tests
- **Passed:** **`89`**
- **Failed:** **`0`**
- **Skipped:** **`0`**
- **Deselected:** **`1`** (`tests/integration/test_live_ollama.py::test_live_ollama_health_and_structured_generation`, marker `@pytest.mark.ollama` — live local Ollama test, excluded in offline mode)
- **Warnings:** `1` (`StarletteDeprecationWarning` for `httpx` with `starlette.testclient`)
- **Duration:** `100.88s` (`0:01:40`)
- **Coverage:** **`88%`** (`7,082` statements, `830` missed; `screenshot_privacy.py`: `100%`, `memory.py`: `98%`, `config.py`: `97%`)
- **Ruff** (`app ui demo tests scripts`, `--ignore E501,UP047`): **`All checks passed!`**
- **mypy** (`app`): **`Success: no issues found in 65 source files`**

*(First clean run logged `88 passed, 1 failed` due to missing `review_note`/`version` NOT NULL columns in the raw SQL insert of the newly added `test_migration_roundtrip.py`; fixed and re-run cleanly to `89 passed, 0 failed`.)*

---

## 4. Low-Memory Operating Profiles & Emergency Cleanup

Configured in [config.py](file:///e:/Test%20pilot/app/config.py), [memory.py](file:///e:/Test%20pilot/app/policy/memory.py), and [.env.example](file:///e:/Test%20pilot/.env.example):

| Profile (`MEMORY_PROFILE`) | Warn | Suspend | Shutdown | AI Context | AI Batch | Idle Timeout |
|---|---:|---:|---:|---:|---:|---:|
| `standard` *(default)* | `85%` | `90%` | `95%` | `2048` | `2` | `300 s` |
| `low_memory` | `75%` | `85%` | `92%` | `1536` | `1` | `120 s` |
| `ultra_low` | `70%` | `80%` | `88%` | `1024` | `1` | `60 s` |
| `custom` | `MEMORY_WARN_PCT` | `MEMORY_SUSPEND_PCT` | `MEMORY_SHUTDOWN_PCT` | user | user | `300 s` |

- **Safeguards default:** `MEMORY_SAFEGUARDS_ENABLED=true`.
- **Emergency cleanup hard rail:** `emergency_cleanup_enabled` is Pydantic-validated to reject `False` (`ValueError: Emergency browser cleanup cannot be disabled in production.`). `enforce_memory_safeguard(..., enforce_emergency_cleanup=True)` unconditionally invokes `on_shutdown` (closing active Chromium sessions) at `>= shutdown_pct`, even if non-emergency warn/suspend checks are bypassed.
- **Health/UI visibility:** Exposed on `GET /api/v1/health`, `GET /api/v1/settings`, and [7_Settings_Health.py](file:///e:/Test%20pilot/ui/pages/7_Settings_Health.py).

### Memory Operating Limits
- On `7.65 GB` Windows hosts, OS + IDE overhead commonly occupies `86–94%` RAM (`0.4–1.1 GB` free).
- Under `standard` (`85/90/95`), real browser scans may emit warnings or return HTTP `429 memory_suspended` when other heavy desktop apps are open.
- Under `low_memory` (`75/85/92`) or `ultra_low` (`70/80/88`), close unused browser tabs/IDEs before starting supervised browser sessions.
- Playwright Chromium peak memory during the prior 30-min soak was `213.4 MB` (released to `0.0 MB` / `0` procs on explicit stop).

---

## 5. Screenshot Masking & Privacy Limitations

- **Implementation:** [screenshot_privacy.py](file:///e:/Test%20pilot/app/runners/screenshot_privacy.py) uses Playwright's compositor-level `mask` overlay (`#1f2937` / RGB `(31, 41, 55)`) prior to PNG encoding across all capture paths: `capture_page_snapshot`, `run_workflow_plan` failure shots, `session_manager` (`capture_current` / `scan_current`), and `run_ui_scan`.
- **Default:** `SCREENSHOT_MASK_SENSITIVE=true` covering `input[type="password"]`, `input[name*="pass" i]`, `input[name*="secret" i]`, `input[name*="token" i]`, `input[name*="api_key" i]`, `input[name*="apikey" i]`, `input[autocomplete="current-password"]`, `input[autocomplete="new-password"]`, `input[autocomplete="cc-number"]`, `input[autocomplete="cc-csc"]`, and `[data-sensitive="true"]`. Customizable via `SCREENSHOT_MASK_SELECTORS` (invalid selectors are logged and skipped safely).
- **Regression Verification ([test_screenshot_masking.py](file:///e:/Test%20pilot/tests/integration/test_screenshot_masking.py)):**
  - Confirmed `>= 99%` of interior pixels inside `#pw`, `#api-tok`, and `#tok-box` matched mask RGB `(31, 41, 55)` in masked captures (`< 10%` in unmasked control).
  - Confirmed non-sensitive `#visible-ok` had `0%` mask pixels.
  - Confirmed default end-to-end API `/capture-current` and `/inspections/scan` store masked PNG artifacts.

### Screenshot Privacy Limitations
1. **Unmatched custom sensitive elements:** Selector-based masking only covers elements matching configured CSS selectors. If an AUT displays plaintext secrets, API keys, PII, or tokens inside plain `<p>` / `<div>` / `<td>` elements **without** a sensitive attribute or matching `name`/`type`, those pixels will still be captured in screenshots.
2. **Canvas / SVG / CSS background text:** Text painted dynamically onto `<canvas>`, `<svg>`, or pseudo-elements (`::before`/`::after`) is only masked if its enclosing container matches a mask selector.
3. **Screenshots in visual baseline diffs:** Masking sensitive areas protects privacy, and changes inside masked rectangles will not trigger pixel diffs.
4. **Local storage:** SQLite and PNG attachments are not encrypted at rest by default; rely on OS user permissions and disk encryption (e.g., BitLocker).

---

## 6. Disposable Database Migration Upgrade & Rollback Verification

Verified in [test_migration_roundtrip.py](file:///e:/Test%20pilot/tests/integration/test_migration_roundtrip.py) on an isolated temporary SQLite DB (`data/testpilot.db` untouched):
1. `alembic upgrade head` → revision `ae347fb4fadc`; confirmed `pilot_comparison_entries` table and `findings.{rationale, element_selector, repro_steps_json}` columns exist.
2. Seeded project + finding row (`FND-001`, `"Test Finding"`).
3. `alembic downgrade 09d1f585463f` → confirmed table and 3 columns dropped cleanly and existing `"Test Finding"` row remained intact.
4. `alembic upgrade head` → revision `ae347fb4fadc`; confirmed columns restored with safe defaults (`""`, `""`, `"[]"`) on `"Test Finding"`, `PRAGMA integrity_check` = `"ok"`, and `PRAGMA foreign_key_check` = `[]`.
5. Existing `test_alembic_roundtrip_migration` (`head` → `base` → `head`) also passed.

---

## 7. Known Unresolved Issues & Limitations

1. **No external company-site validation yet:** All testing and benchmarks used local synthetic fixtures on `127.0.0.1`. Do not claim company-site or production readiness prior to an authorized supervised pilot.
2. **Experimental AI generation (`NFR-07`) remains `FAILED / EXPERIMENTAL`:** `AI_PROVIDER=disabled` is default; free-form AI case generation previously scored `7/30` usable on `qwen2.5:1.5b`.
3. **Live Ollama test deselected in offline suite:** `tests/integration/test_live_ollama.py::test_live_ollama_health_and_structured_generation` was intentionally deselected (`-m "not ollama"`).
4. **Bounded typo dictionary:** High-confidence curated list (not a full spellchecker); prioritizes precision over exhaustive dictionary coverage.
5. **Screenshot masking is selector-based:** Arbitrary plaintext secrets rendered in untagged DOM elements require adding selectors to `SCREENSHOT_MASK_SELECTORS`.
6. **High baseline host RAM on 8 GB Windows:** Running heavy desktop tools alongside Chromium can trigger `warning`/`suspend` safeguards.
7. **Unencrypted local DB & attachments:** Rely on OS permissions and full-disk encryption.
8. **Starlette deprecation warning:** `httpx` with `starlette.testclient` emits 1 non-blocking warning in pytest.
