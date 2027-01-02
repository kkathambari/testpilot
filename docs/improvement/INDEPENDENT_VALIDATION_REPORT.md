# Independent Principal Engineering Validation Report — TestPilot AI

**Date:** 2026-12-31
**Audited Baseline:** Branch `feat/release-quality-hardening` @ `557a9c0` (clean tree)
**Final Audited Commit (prior to this report):** `d024090`
**Scope:** Independent adversarial code audit, uninterrupted full-suite testing, Bandit & `pip-audit` scanning, 5-repetition performance profiling, real Streamlit UI capture, formatting cleanup, and honest release-readiness scoring.
**Remote / Tag Status:** Branch is **local only** (not pushed, not merged, `v1.2.0` **not tagged**).

---

## 1. Discrepancies Found Between `FINAL_ENGINEERING_REPORT.md` (`557a9c0`) and Reality

Every prior claim was checked against actual code and fresh executions:

| Prior Claim (`557a9c0`) | Actual Verified State | Impact |
|---|---|---|
| "74 files would be reformatted" | **`85` files** needed reformatting (`86` formatted in `ee99b7c`) | Minor stale metric (now fixed) |
| `accessibility.py`, `taxonomy.py`, `test_design.py`, `outcomes.py`, `requeue_job_bounded`, `secure_delete_file`, `apply_manual_masks` marked `Verified` | **Zero runtime callers** in `app/` or `ui/` — tested as standalone unit modules only | **Significant overstatement**; must be wired before claiming user-facing availability |
| SSRF guard covers DNS rebinding | `resolve_dns=False` was hardcoded at both call sites in `app/runners/policy_adapter.py` | **Fixed for `fetch_openapi_spec_from_env()`** (`cc7cacc`); still optional elsewhere |
| Centralized secret redaction prevents leaks in DB | `app/services/bugs.py` persisted `title`/`actual`/`expected`/`steps`/`retest_note` **unredacted** into SQLite | **Fixed & regression-tested against raw `testpilot.db*` bytes** (`cc7cacc`) |
| Backup & API streaming protected against exhaustion | `verify_backup_staged()` had `startswith` prefix zip-slip + no zip-bomb cap; `api.py` & `fetch_openapi_spec_from_env` used `resp.iter_bytes()` (auto-decompresses gzip/deflate bombs before checking size) | **Both fixed & regression-tested** (`cc7cacc`) |
| UI `api_lab.png` / Dashboard screenshots blocked | Captured & visually inspected **4 real screenshots** (`dashboard`, `website_inspector`, `api_lab`, `settings_health`) using isolated `USERPROFILE` outside sandbox | Also caught & fixed blue `st.info` on `RAM Status: SHUTDOWN` in `ui/Home.py` |
| `pip-audit` & `bandit` unverified | Executed locally: Bandit `0` High / `0` Medium / `13` Low (all FP); **`pip-audit`: `183` advisories in 3 packages!** | **Major release blocker** (`pypdf==5.9.0`, `pillow==11.3.0`) |
| Uninterrupted full suite not yet run | Executed end-to-end 4 times; final commit `d024090` achieved **`149 passed, 0 failed, 1 deselected` in `153.89s` (`89%` cov)** | Verified green on `d024090` |

---

## 2. Security Audit Findings & Remediation

| # | Severity | Affected File & Function | Reproduction / Root Cause | Fix & Regression Test | Residual Risk |
|---|---|---|---|---|---|
| S-1 | **HIGH** | `pyproject.toml`, `pypdf==5.9.0` (`104` advisories), `pillow==11.3.0` (`77` advisories), `pytest==8.4.2` (`2` dev advisories) | `pip_audit` against live PyPI advisory DB (`docs/improvement/raw_logs/pip_audit.log`) | **Not auto-upgraded** (major-version bumps `<6.0` → `6.x`, `<12.0` → `13.x` require compatibility testing). Documented in `SECURITY.md` & Release Gate | **OPEN BLOCKER** — untrusted PDFs & PNGs pass through `pypdf` and `pillow` |
| S-2 | **HIGH** | `app/services/reporting_service.py::verify_backup_staged` | Used `str(target).startswith(str(base_resolved))` (prefix-collision zip-slip) and blind `zf.extractall()` (no file-count or decompressed byte cap) | Switched to `target.relative_to(base_resolved)`, blocked backslashes/nulls, capped `5,000` files & `250 MB` streamed extract (`cc7cacc`). Test: `test_backup_zip_slip_prefix_and_traversal_blocked` | Relies on local operator backups |
| S-3 | **HIGH** | `app/runners/api.py::execute_api_request`, `app/services/api_lab_service.py::fetch_openapi_spec_from_env` | `resp.iter_bytes()` silently decompresses `gzip`/`deflate`/`br` before byte-cap slicing | Sends `Accept-Encoding: identity`, streams `resp.iter_raw()`, uses bounded `zlib.decompressobj().decompress(chunk, remaining + 1)`, rejects unknown encodings (`cc7cacc`). Test: `test_api_runner_blocks_gzip_bomb_and_unknown_encoding` | Single-chunk CPU cost bounded by `remaining + 1` |
| S-4 | **MEDIUM** | `app/services/bugs.py::create_bug`, `update_bug` | Stored raw `title`/`actual`/`expected`/`steps`/`retest_note` into SQLite before `redact_text()` | Applied `redact_text()` across all bug text fields prior to persistence (`cc7cacc`). Test: `test_canary_secret_absent_from_raw_sqlite_db_bytes` | Unstructured novel secrets require custom regex config |
| S-5 | **MEDIUM** | `app/runners/policy_adapter.py::is_url_in_scope` | Hardcoded `resolve_dns=False`, bypassing `ssrf.py` DNS-rebinding defense | Exposed `resolve_dns` parameter and enabled `resolve_dns=True` in `fetch_openapi_spec_from_env()` for non-`local` hosts (`cc7cacc`). Test: `test_dns_rebinding_guard_blocks_metadata_and_loopback` | TOCTOU DNS rebinding between check & socket connect remains possible without IP pinning |
| S-6 | **LOW** | `.github/workflows/ci.yml` | `pip-audit` step uses `continue-on-error: true` | Documented honestly; recommend removing once S-1 packages are upgraded | CI will not fail on CVEs while `continue-on-error: true` remains |
| S-7 | **LOW** | `app/runners/session_manager.py::navigate` | Retry issued a second `page.goto()` after `200 ms`, interrupting an already-committing navigation (caught by uninterrupted full run on `ee99b7c`) | Waits `300 ms` and checks `sanitize_route(page.url) != sanitize_route(target)` before retrying (`d024090`) | Chromium async nav races remain inherently timing-sensitive under extreme RAM pressure |
| S-8 | **LOW** | `ui/Home.py` & `ui/pages/7_Settings_Health.py` | `RAM Status: SHUTDOWN` rendered in blue `st.info`; metric values `"6.66 / 7.65 G..."` and `"0.0 MB (0 pro..."` truncate in 4-col layout | Fixed `Home.py` banner to use `st.error`/`st.warning` paired with explicit text (`cc7cacc`); truncation in `7_Settings_Health.py` noted | Minor visual truncation |

**Bandit (`bandit==1.9.4`) result (`20,178` LOC, `0` skipped files, `0` `#nosec`):**
- **High:** `0` | **Medium:** `0` | **Low:** `13` (all verified false positives: `B105` on `"pass"`/`"PASS"` enum values, typo dict `"password"`, counter dicts `{"pass": 0}`; `B101` on mypy non-`None` narrowing asserts).

**Gitleaks:** **`BLOCKED`** — not installed locally.

---

## 3. Complete Quality Gate Verification (`d024090`)

| Check | Result | Duration / Evidence |
|---|---|---|
| `ruff check app ui demo tests` | **`All checks passed!` (exit 0)** | Verified after `ee99b7c` |
| `ruff format --check app ui demo tests` | **`148 files already formatted` (exit 0)** | Dedicated format-only commit `ee99b7c` |
| `mypy app` | **`Success: no issues found in 86 source files` (exit 0)** | Verified after `ee99b7c` |
| `pytest -m "not ollama" -q --cov=app --cov-report=term-missing --cov-report=html` | **`149 passed, 0 failed, 1 deselected, 1 warning`** | **`153.89s`**, **`89%` coverage (`9,006` stmts, `1,006` missed)** (`docs/improvement/raw_logs/final_independent_pytest_verified.log`) |
| Historical run on `557a9c0` | `145 passed, 0 failed, 1 deselected, 1 warning` | `177.47s`, `89%` cov (`independent_pytest_baseline.log`) |
| Historical run on `ee99b7c` | `148 passed, 1 failed` (`test_site_crawl_e2e` hit `.env` `92%` RAM guard) | Fixed in `a4dd568` |
| Historical run on `a4dd568` | `148 passed, 1 failed` (`session_manager` self-interrupting retry race) | Fixed in `d024090` |

**Warning observed:** `StarletteDeprecationWarning: Using httpx with starlette.testclient is deprecated; install httpx2 instead.`

---

## 4. Fair Testing-Intelligence Benchmark

| Approach | Split / Dataset | Schema Valid | Traceability | Usable / Quality | Contradictions | Latency | Status |
|---|---|---:|---:|---:|---:|---:|---|
| **Deterministic Test-Design Engine** (`app/ai/test_design.py`) | `hybrid_ai_eval_dev.json` (`5` reqs, `38` cases) | `100.0%` | `100.0%` | Not human-graded | `0` blocked | `7.05 ms` | **VERIFIED (automated)** |
| **Deterministic Test-Design Engine** (`app/ai/test_design.py`) | `hybrid_ai_eval_holdout.json` (`5` reqs, `25` cases) | `100.0%` | `100.0%` | Not human-graded | `0` blocked | **`0.94 ms` median** (5x: `0.92–2.22 ms`) | **VERIFIED (automated)** |
| **Ollama-only (`qwen2.5:1.5b`)** | Live `127.0.0.1:11434` | — | — | Historical Phase 1B (`7/30` usable, `66.6/100`, different 30-case dataset) | — | — | **BLOCKED** (Ollama unreachable even outside sandbox) |
| **Hybrid (Deterministic + Ollama)** | Same dev/holdout split | — | — | — | — | — | **BLOCKED** (Ollama unreachable) |

*No cross-dataset comparison is claimed as equivalent. Ollama-only and hybrid runs are strictly `BLOCKED`.*

---

## 5. 5-Repetition Performance Measurements (`eval/independent_perf_benchmark.json`)

Host state during profiling: Windows x64, `7.65 GB` total RAM, **`6.71 GB` used (`87%`, `status=warning`)**, `0.94 GB` available, `0` Chromium procs.

| Metric | Min | Median | Max | Notes |
|---|---:|---:|---:|---|
| Cold `from app.main import create_app` | `5059.37 ms` | **`6444.73 ms`** | `6699.33 ms` | **`-X importtime` cumulative: `3516.47 ms`**; top self-times: `sqlalchemy.util.compat` (`263.12 ms`), `app.api.api_lab_routes` (`84.27 ms`), `app.main` (`76.09 ms`), `app.api.browser_routes` (`61.11 ms`), `fastapi.exceptions` (`58.21 ms`), `fastapi.openapi.models` (`56.28 ms`). Variance from `4.15 s → 6.70 s` is explained by disk/RAM pressure at `87–94%` host RAM + eager import of all 6 router modules & `openpyxl`. |
| FastAPI lifespan startup (`/healthz` 200) | `176.40 ms` | **`373.52 ms`** | `509.60 ms` | Excludes import time |
| Combined FastAPI + Streamlit startup | `5.75 s` | `5.79 s` (2 runs) | `5.82 s` | `capture_ui_screenshots.py` runs |
| Python RSS after import | `61.7 MB` | **`108.5 MB`** | `108.6 MB` | 4 of 5 runs ~`108.5 MB` |
| Deterministic gen (5 holdout reqs / 25 cases) | `0.92 ms` | **`0.94 ms`** | `2.22 ms` | Zero LLM / network |
| 30-minute stability soak on `d024090` | — | — | — | **NOT TESTED** on this commit (historical soak `92c63d7` preserved) |

---

## 6. Genuine Running UI Screenshots (Visually Inspected)

- [dashboard.png](file:///e:/Test%20pilot/docs/screenshots/dashboard.png) — Shows `AI: DISABLED`, amber `RAM Status: SUSPEND (91% host used)`, safety-rail banner, metrics, guided 13-step checklist, and recent activity.
- [website_inspector.png](file:///e:/Test%20pilot/docs/screenshots/website_inspector.png) — Isolated browser session launch form with explicit scope confirmation checkbox.
- [api_lab.png](file:///e:/Test%20pilot/docs/screenshots/api_lab.png) — Create API Request Draft form, `Requests & Execute`, `Import / Sync (Postman & OpenAPI)`, and `Run History & Compare` tabs.
- [settings_health.png](file:///e:/Test%20pilot/docs/screenshots/settings_health.png) — `API Status OK`, `DB Integrity OK`, `ae347fb4fadc`, `low_memory` profile, `Emergency Cleanup: ENFORCED`, `Screenshot Masking: ON`, AI disabled status.

---

## 7. Honest Scores Out of 10 (Independent Assessment)

| Dimension | Score | Evidence & What Is Needed for `9.5/10` |
|---|---:|---|
| **Architecture** | **8.0 / 10** | Clean domain-split `models/` & `routes/`, WAL SQLite, single-use SQL approvals, typed contracts. *Gap:* wire standalone helpers (`test_design`, `taxonomy`, `accessibility`, `outcomes`, `requeue_job_bounded`) into live services & UI; lazy-import `openpyxl`/document extractors. |
| **Security** | **7.0 / 10** | Strong SSRF, read-only crawl policy, streaming gzip-bomb guard, zip-slip fix, SQLite bug redaction, Bandit `0` High/Med, Streamlit CORS enabled. *Gap:* **183 open `pip-audit` advisories** (`pypdf`/`pillow`), `gitleaks` unrun, `continue-on-error` on `pip-audit` in CI. |
| **Reliability** | **8.5 / 10** | Uninterrupted `149/149` green pass, `89%` coverage, migration roundtrip, cross-platform RAM safeguards, fixed `session_manager` nav race. *Gap:* re-run 30-min soak on current commit; eliminate occasional Chromium async nav sensitivity. |
| **Testing intelligence** | **6.5 / 10** | Fast, deterministic EP/BVA/decision/state/pairwise engine (`100%` traceability, `<1 ms`) + honest contradiction checker. *Gap:* not yet wired into UI; live Ollama/hybrid benchmark blocked & historical `qwen2.5:1.5b` scored `7/30` usable. |
| **Performance** | **7.5 / 10** | `<1 ms` deterministic design, `~374 ms` lifespan startup, `108.5 MB` RSS, streaming response caps. *Gap:* `5.1–6.7 s` cold import time (lazy-load heavy routers/libs) and high baseline host RAM pressure. |
| **Maintainability** | **8.5 / 10** | `ruff check` `0`, `ruff format` `148/148`, `mypy` `0` across `86` files, small clean commits, modular packages. *Gap:* resolve unwired modules and `StarletteDeprecationWarning`. |
| **UX** | **8.0 / 10** | Clean grouped 15-page UI, real verified screenshots, semantic RAM banner, guided 13-step checklist. *Gap:* minor metric truncation in `7_Settings_Health.py` (`6.66 / 7.65 G...`) and end-to-end visual capture of all remaining pages. |
| **DevOps** | **7.5 / 10** | Full `.github/workflows/ci.yml` + `docker-smoke.yml`, Codespaces devcontainer, MIT `LICENSE`, `CHANGELOG.md`, `CONTRIBUTING.md`, synced `1.2.0`. *Gap:* branch not yet pushed to verify GitHub Actions green; `pip-audit` non-blocking. |
| **Documentation** | **8.5 / 10** | Comprehensive, honest threat model, Mermaid diagram, reproducible JSON benchmarks, raw logs, realistic limitations. *Gap:* reconcile `FINAL_ENGINEERING_REPORT.md` historical notes with this independent report (done via cross-reference). |
| **Release readiness** | **6.5 / 10** | Not safe to tag `v1.2.0` until `pypdf`/`pillow` CVEs are resolved, branch CI runs green on GitHub, and new modules are wired (or scoped clearly as library-only). |

---

## 8. Final Verdict & Next 3 Highest-Priority Actions

**Safe to merge/tag `v1.2.0` right now?** **NO.**
It is **ready for an internal code review and supervised local pilot** (with `AI_PROVIDER=disabled`), **not** ready to merge to `main` or tag `v1.2.0`.

**Top 3 highest-priority actions:**
1. **Upgrade `pypdf` (`6.x`), `pillow` (`13.x`), and `pytest` (`9.x`)** on a compatibility-tested commit, re-run `pip_audit` until `0` known CVEs, and remove `continue-on-error: true` in `.github/workflows/ci.yml`.
2. **Wire the standalone modules into live API/UI flows** (start with `app/ai/test_design.py` on `3_Test_Design.py`, `accessibility.py` + `taxonomy.py` in `inspections_service.py`, and `secure_delete_file` / `apply_manual_masks` in evidence actions) — or explicitly remove unused exports so nothing appears misleadingly shipped.
3. **Push `feat/release-quality-hardening` after user approval** to verify GitHub Actions (`ci.yml` + `docker-smoke.yml`), run `gitleaks`, and complete at least 3–5 real human pilot sessions in Layer C before tagging `v1.2.0`.
