# TestPilot AI — Release Candidate Acceptance Report

**Date**: 27 December 2026
**Baseline audited**: `796ec81` (SRS v2.0 Phases 1–6 + Practical Acceptance & Hardening)
**Database revision**: `09d1f585463f` (head; no new migration required for RC)
**Host**: Windows x64 · **`7.65 GB` total RAM** · `4` logical CPUs · Python `3.12.13` · Playwright Chromium `161.0.8219.4` (v1260)

> **Release Candidate Verdict**: **READY FOR SUPERVISED DAILY QA USE on authorized non-production targets (`AI_PROVIDER=disabled`).**
> **Explicit Caveats**:
> - **NOT** validated against an external company website/API yet (requires written authorization & scope).
> - **30-minute and 60-minute continuous soak tests** were **NOT** executed inside this session (scripted and ready via `scripts/run_stability_soak.py --minutes 30|60 --cycles 0`); a live **15-cycle persistent-session soak** was executed and verified below.
> - **Free-form AI test-case generation (`NFR-07`)** remains **`FAILED / EXPERIMENTAL`** (`7/30` usable on `qwen2.5:1.5b` in Phase 1B).

---

## 1. Priority 1 — Persistent Interactive Browser Session
- **Implemented** in `app/runners/session_manager.py` (dedicated single-thread Playwright owner, idle auto-cleanup, `atexit` + FastAPI lifespan teardown, no cookies saved to disk, password values never read).
- **Wired** into `app/services/browser_service.py`, `app/api/browser_routes.py` (`/status`, `/navigate`, `/capture-current`, `/scan-current`, `/field-check`, `/stop`), `app/main.py`, and `ui/pages/8_Website_Inspector.py` (headed/headless launch, capture/scan/field-check without reloading, explicit **Close Browser & Release RAM** button).
- **Verified**: `test_persistent_live_session_and_subresource_isolation` **PASSED** (external `<img>`/`fetch()` subresources aborted, out-of-scope navigation blocked, cross-project `404`, non-submitting field check without reload, text/layout scan on live page, clean stop).

---

## 2. Priority 2 — Blind Holdout Evaluation (54 Unseen Scenarios, Rules Frozen)
- **Frozen rule SHA-256 hashes** recorded **before** evaluation (zero tuning applied):
  - `app/inspections/text_rules.py`: `5f43da8b280f9614820e71e0a2d10cfc85082c48098d7c2c81f16603a1e15436`
  - `app/inspections/ui_rules.py`: `dfd818d018939a3276d59da48cdd89a1de73b2fac0b91b08d81bd97f72f08a8c`
  - `app/inspections/visual_diff.py`: `4500a4b2114157bfc8bf68d1eb0162259e41b306c6d98725a43b6cb8ff1cef78`
  - `app/inspections/input_cases.py`: `1eb476ff0be653d2a07a846413f7691291426a22cd69abbdfc70f5bb85b07cfb`
  - `app/inspections/api_assertions.py`: `ef191edfda99b795168e20999133c8e8afbf1deb4b5e034fd9069196e5dce8b2`
- **Artifacts**: [eval/blind_holdout_dataset.json](../../eval/blind_holdout_dataset.json), [eval/blind_holdout_results.json](../../eval/blind_holdout_results.json), [scripts/run_blind_holdout_eval.py](../../scripts/run_blind_holdout_eval.py).

| Category | TP | FP | FN | TN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Workflow inconsistencies** | 6 | 0 | 0 | 2 | **100.0%** | **100.0%** | **100.0%** |
| **Extra / missing characters** | 5 | 0 | 2 | 1 | **100.0%** | **71.4%** | **83.3%** |
| **Text & formatting** | 4 | 0 | 1 | 3 | **100.0%** | **80.0%** | **88.9%** |
| **Responsive UI** (`1440`/`768`/`390`) | 5 | 0 | 1 | 2 | **100.0%** | **83.3%** | **90.9%** |
| **Input validation** | 6 | 0 | 0 | 2 | **100.0%** | **100.0%** | **100.0%** |
| **API response inconsistencies** | 7 | 0 | 0 | 1 | **100.0%** | **100.0%** | **100.0%** |
| **Clean & intentional variations** | 0 | 1 | 0 | 5 | — | — | — |
| **OVERALL (54 unseen scenarios)** | **33** | **1** | **4** | **16** | **97.1%** | **89.2%** | **93.0%** |

**Raw Un-Tuned False Negatives (4) & False Positives (1)**:
- `FN H-CH-05`: `Reference|Code` (embedded single pipe not matched by trailing stray-symbol regex).
- `FN H-CH-07`: `Ordr Dtails` (spelling typo without bundled dictionary).
- `FN H-TX-05`: leading/trailing HTML spaces (trimmed by browser rendering).
- `FN H-UI-03`: clipped `<span class="badge">` (`PHASE3_SCAN_SCRIPT` checks `button,input,select,textarea,a,div`, not `span`).
- `FP H-CL-03`: clean `Order #4021` triggered stray-symbol regex (use allowlist / manual dismissal; logged as future polish item without altering blind scores).

**Manual review effort**: `24` confirm_bug, `6` clarify_expected, `2` triage_blocker, `4` manual_missed_review, `1` false_positive_to_dismiss.

---

## 3. Priority 3 — Resource & Stability Testing (Windows 8 GB RAM, `AI_PROVIDER=disabled`)
Artifact: [eval/stability_soak_results.json](../../eval/stability_soak_results.json) · Runner: [scripts/run_stability_soak.py](../../scripts/run_stability_soak.py)

| Metric | Measured Value |
|---|---|
| Host RAM / CPUs | **`7.65 GB` total**, `4` logical CPUs |
| Startup latency (FastAPI / Streamlit) | **`6.06 s`** / **`12.69 s`** |
| **15-cycle persistent session soak** (nav + capture + scan) | **`7.42 s` total** (**`300.5 ms`/cycle** — ~6× faster than cold launch) |
| Python RSS start / cycle 1 / cycle 15 / peak | `127.4 MB` / `136.7 MB` / `137.0 MB` / **`137.0 MB`** |
| **Python RSS growth slope** | **`+0.021 MB/cycle`** (flat — no leak observed) |
| Python CPU time (15 cycles) | `0.98 s` |
| System RAM before → after browser close | `0.78 GB` free (`89%`) → **`1.04 GB` free (`86%`)** (**`+0.26 GB` / ~`266 MB` reclaimed**) |
| 30-min / 60-min continuous runs | **Not executed live in this turn** — reproducible commands provided in [WINDOWS_INSTALL_GUIDE.md](../WINDOWS_INSTALL_GUIDE.md) |

---

## 4. Priority 4 — Security Hardening & Atomic Concurrency Fix
**Confirmed flaw fixed**: Replaced non-atomic `consumed_at` read-check-write in `app/services/browser_service.py`, `app/services/api_lab_service.py`, and `app/services/agent_service.py` with **atomic conditional SQL `UPDATE ... WHERE id = :id AND consumed_at IS NULL`** checking `rowcount == 1`.

| Security Control | Status | Evidence |
|---|---|---|
| Atomic single-use approval under 5 concurrent threads | **PASS** | `test_atomic_single_use_api_approval_under_concurrency`: **exact 1× `200`, 4× `400`** |
| Subresource blocking (`<img>` / `fetch()` to external origin) | **PASS** | `test_persistent_live_session_and_subresource_isolation`: `scope_blocked` captured |
| Out-of-scope navigation & pre-DNS 3xx redirect blocking | **PASS** | Persistent session nav → `400`; HTTPX & Playwright redirect tests PASS |
| Secret redaction (API responses, raw DB bytes, CSV exports) | **PASS** | Verified zero occurrence of `CONCURRENCY_SECRET_TOKEN_XYZ_777` & `BENCH_BEARER_SECRET_VALUE_424242` |
| Project isolation (`404`) across live session endpoints | **PASS** | Second project denied with `404` |
| Cancellation, single-use replay, `422` validation | **PASS** | Full suite PASS |

*(Note: Screenshots visually capture whatever the app renders; testers rely on `type="password"` masking and avoid displaying raw tokens on screen.)*

---

## 5. Priority 5 — Release Candidate Documentation & Verification Logs
- [WINDOWS_INSTALL_GUIDE.md](../WINDOWS_INSTALL_GUIDE.md)
- [DAILY_TESTER_GUIDE.md](../DAILY_TESTER_GUIDE.md)
- [LIMITATIONS_AND_TROUBLESHOOTING.md](../LIMITATIONS_AND_TROUBLESHOOTING.md)
- **Full RC Pytest Suite Log** (local, git-ignored `*.log`): [rc_pytest_log.txt](rc_pytest_log.txt) — **`79 passed, 1 deselected, 1 warning in 73.68s`** (**`88%` coverage**, `6,776` stmts)
- **Ruff (`app ui demo tests scripts`)**: **`All checks passed!`**
- **Mypy (`app`)**: **`Success: no issues found in 63 source files`**
