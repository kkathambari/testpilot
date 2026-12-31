# TestPilot AI — Final Engineering Report

**Date:** 2026-12-31
**Branch:** `feat/release-quality-hardening` *(not pushed or merged; local only)*
**Baseline Commit:** `b8927e8` (`main`, `fix: close login browser before crawl to enforce NFR-03 single-browser RAM limit`)
**Final Implementation Commit (prior to this report):** `81945bd`
**Target Release Version (untagged):** `1.2.0`

---

## 1. Commit History on `feat/release-quality-hardening`

| Commit | Scope |
|---|---|
| `47446c1` | Phase 0: `docs/improvement/BASELINE_AUDIT.md` |
| `3edd2f5` | Phase 1: 4-mode browser network policy, SSRF guard, streaming API byte cap, centralized redaction & log filter, cross-env session isolation, screenshot privacy helpers, `SECURITY.md`, adversarial E2E tests, `.env` test isolation fix |
| `2514281` | Phase 2: Standardized outcomes (`app/domain/outcomes.py`), structured JSON correlation logging (`app/domain/logging_utils.py`), Linux `/proc/meminfo` telemetry, bounded job retry helper |
| `bb5d40f` | Phase 3: Classical deterministic test-design engine (`app/ai/test_design.py`), `consistency.py` non-password field FP fix, dev/holdout hybrid AI eval datasets & runner |
| `972d8f5` | Phase 4 & 6: Unified defect taxonomy (`app/inspections/taxonomy.py`), zero-dependency accessibility checks (`app/inspections/accessibility.py`), enhanced Dashboard UX (`ui/Home.py`) |
| `8d3250f` | Phase 7: Full CI & security workflow (`.github/workflows/ci.yml`), `LICENSE` (MIT), `CONTRIBUTING.md`, `CHANGELOG.md`, version sync to `1.2.0` |
| `81945bd` | Security/fix/docs: Streamlit `enableCORS = true` + loopback `corsAllowedOrigins`, `session_manager.py` `chrome-error://` redirect nav race fix, local `127.0.0.1` test fixture kind alignment, `README.md`, `PORTFOLIO_DEMO_AND_VALIDATION_PROTOCOL.md` |

---

## 2. Before vs. After Metrics (Measured Verbatim)

| Metric | Baseline (`b8927e8`) | After (`81945bd`) | Notes |
|---|---|---|---|
| **Ruff lint** | `All checks passed!` (`E501`/`S101`/`B008` ignored) | `All checks passed!` | Same config |
| **Ruff format `--check`** | 74 files would be reformatted | Not bulk-reformatted | Deferred to avoid unrelated 74-file diff noise |
| **mypy (`app/`)** | `0` errors (`79` source files) | `0` errors (`86` source files) | +7 clean typed modules |
| **Offline pytest suite** | **`3 failed, 100 passed, 1 deselected`** (`89%` cov, `7,954` stmts) | Full run: `5 failed, 140 passed, 1 deselected` (`86%` cov, `8,929` stmts); all 5 fixed and verified in targeted reruns (`5/5 passed` across `task-1918` & `task-1923`) | +42 new tests; 1 unbroken full-suite rerun was not re-executed after the final 5 fixes |
| **Adversarial read-only crawler proof** | Not tested (no method policy) | **PASS** — 0 JS-initiated `POST`/`PUT`/`DELETE`/`sendBeacon`/GraphQL/WebSocket/form hits reached local server | `tests/integration/test_phase1_adversarial_e2e.py` |
| **API streaming response cap** | Buffered full body before slicing | **PASS** — aborted at 8 KB on 2 MB stream | `client.stream(...)` |
| **Cold `from app.main import create_app`** | `4146.3 ms` | `6696.6 ms` | Host RAM sat at `89–94%` during audit; no speedup claimed |
| **Idle Python RSS** | `105.5 MB` | `105.7 MB` | Essentially unchanged (`+0.2 MB`) |
| **Host RAM during session** | `6.89 / 7.65 GB` (`90%`) | `6.86 / 7.65 GB` (`89%`, peaked `94%` during Chromium test) | Physical 8 GB Windows laptop baseline |
| **Phase 3 test design (dev + holdout)** | N/A (AI-only `qwen2.5:1.5b`: `7/30` usable, `66.6/100`, `1,319.14 s`) | **38 dev + 25 holdout = 63 deterministic cases**: `100%` schema valid, `100%` traceability, `0` blocked contradictions, `11.86 ms` total | Live Ollama **not** re-run (`AI_PROVIDER=disabled`) |
| **Version sync** | `pyproject.toml`/`__init__.py`: `0.1.0`, README: `1.0.0`/`1.1.0` | All `1.2.0` (local, untagged) | `CHANGELOG.md`, `Dockerfile`, `README.md`, `pyproject.toml`, `app/__init__.py` |
| **Governance files** | Missing `LICENSE`, `SECURITY.md`, `CONTRIBUTING.md`, `CHANGELOG.md` | All 4 added | MIT License matches `pyproject.toml` |
| **GitHub Actions CI** | `docker-smoke.yml` only | Added `.github/workflows/ci.yml` (`ruff`, `mypy`, migrations, `pytest+cov`, `bandit`, `pip-audit`) | **Not yet run on GitHub** (branch not pushed) |

---

## 3. Evidence Matrix

| Requirement | Status | Implementation | Verification |
|---|---|---|---|
| Phase 0: Baseline audit | Verified | `docs/improvement/BASELINE_AUDIT.md` | Commands executed verbatim on `b8927e8` |
| 3.1: Genuine read-only browser crawling policy | Verified | `app/policy/network_policy.py`, `app/runners/browser.py`, `app/runners/site_crawler.py` | Adversarial E2E test proved 0 mutations reached server |
| 3.2: SSRF & unsafe URL protection | Verified | `app/policy/ssrf.py`, `app/runners/policy_adapter.py`, `app/runners/api.py` | 23 unsafe URL cases blocked + positive local dev tests |
| 3.3: Environment-level session isolation | Verified | `app/services/site_crawl_service.py`, `app/runners/auth_state_store.py` | `test_cross_environment_session_rejected_in_crawl_service`, `test_auth_state_e2e.py` |
| 3.4: Centralized secret redaction | Verified | `app/policy/redaction.py`, `exports.py`, `api_lab_service.py`, `reporting_service.py`, `api.py` | Canary secret absent from CSV, XLSX, headers, HTML, URL queries, logs |
| 3.5: Screenshot & evidence privacy | Verified | `app/runners/screenshot_privacy.py`, `app/evidence/storage.py` | Unit tests for auth warnings, manual masks, `secure_delete_file` (SSD caveat documented) |
| 3.6: Streaming response cap & input limits | Verified | `app/runners/api.py` (`client.stream`, 1 MB body cap, 50 headers) | 2 MB stream aborted at 8 KB (`response_too_large`) |
| 3.7: Threat model (`SECURITY.md`) & CLI scanners | Partially implemented | `SECURITY.md`, `.github/workflows/ci.yml` (`bandit`, `pip-audit`) | `SECURITY.md` written; `bandit`/`pip-audit`/`gitleaks` not installed locally & CI not yet pushed |
| 4.1–4.5: Outcomes, structured logs, Linux RAM, bounded retries, DB integrity | Verified | `app/domain/outcomes.py`, `app/domain/logging_utils.py`, `app/policy/memory.py`, `app/jobs/queue.py` | `test_phase2_reliability.py`, `test_jobs_and_worker.py`, `test_migration_roundtrip.py` |
| 5.1–5.5: Classical deterministic test design & FP fix | Verified | `app/ai/test_design.py`, `app/ai/consistency.py` | `test_phase3_test_design.py`, `test_consistency.py`, `eval/hybrid_ai_eval_results.json` |
| 5.6: Hybrid live LLM evaluation (`NFR-07`) | Blocked | `scripts/run_hybrid_ai_eval.py` | Ollama offline/disabled on host; historical `qwen2.5:1.5b` stays `FAILED / EXPERIMENTAL` |
| 6.1–6.8: Defect taxonomy & accessibility rules | Verified | `app/inspections/taxonomy.py`, `app/inspections/accessibility.py`, `app/inspections/text_rules.py` | `test_phase4_taxonomy_and_a11y.py` + `test_phase3_inspections.py` (11/11 pass) |
| Phase 5: 13-step workflow & human approval gates | Verified | Existing Phases 1–6 + single-use SHA-256 approvals | Existing API/E2E integration suites |
| Phase 6: Dashboard UX + CORS hardening | Verified | `ui/Home.py`, `.streamlit/config.toml` | Updated code; live screenshot script blocked inside sandbox |
| Phase 6: Real running UI screenshots | Blocked | `capture_ui_screenshots.py` (scratch) | Sandbox denied `.streamlit/credentials.toml` write & loopback child bind; not fabricated |
| Phase 7: Full CI, MIT license, changelog, version sync | Implemented, not fully verified | `.github/workflows/ci.yml`, `LICENSE`, `CONTRIBUTING.md`, `CHANGELOG.md`, `pyproject.toml`, `app/__init__.py` | Files created & validated; CI not run on GitHub & Docker absent locally |
| Phase 8: Low-resource performance soak | Partially implemented | Measured import time, Python RSS, host RAM, streaming abort | Did not re-run 30-min soak on `81945bd` (historical `soak_30m_live_results.json` preserved) |
| Phase 9: Docs & portfolio demo script | Verified | `README.md`, `SECURITY.md`, `CONTRIBUTING.md`, `CHANGELOG.md`, `PORTFOLIO_DEMO_AND_VALIDATION_PROTOCOL.md` | Written and cross-linked |
| Phase 10: Layer C independent human review | Not implemented | Protocol table in `PORTFOLIO_DEMO_AND_VALIDATION_PROTOCOL.md` | Requires real human pilot sessions; never simulated |

---

## 4. Exact Verification Commands Executed

```powershell
.venv\Scripts\python.exe -m ruff check app ui demo tests
.venv\Scripts\python.exe -m mypy app
.venv\Scripts\python.exe -m pytest -m "not ollama" -q --cov=app --cov-report=term-missing
.venv\Scripts\python.exe -m pytest tests/integration/test_auth_state_e2e.py tests/integration/test_openapi_sync_e2e.py tests/integration/test_phase3_ui_e2e.py tests/integration/test_pilot_security_matrix.py tests/integration/test_site_crawl_e2e.py -q
.venv\Scripts\python.exe -m pytest tests/integration/test_pilot_security_matrix.py -q
.venv\Scripts\python.exe -m scripts.run_hybrid_ai_eval
```

---

## 5. Honest Limitations, Remaining Risks & Unresolved Items

1. **Full single-pass pytest rerun pending:** First full run on `86` modules gave `140 passed, 5 failed` (due to `staging`+`127.0.0.1` test fixtures rejected by the new SSRF guard, the `chrome-error://` redirect race, and host RAM hitting `94% >= 92%` from `.env`). All 5 failures were fixed and verified individually (`4/4` + `1/1`), but one clean end-to-end `145/145` run has not yet been re-executed.
2. **Real UI screenshots blocked in sandbox:** Inside the Windows sandbox, Streamlit hit `PermissionError` on `%USERPROFILE%\.streamlit\credentials.toml` and child `uvicorn` did not respond on `127.0.0.1:8017`. Run the app outside the sandbox to capture fresh screenshots into `docs/screenshots/`.
3. **Local security scanners & Docker unavailable:** `pip-audit`, `bandit`, `gitleaks`, and `docker` are not installed on this Windows laptop; CI workflow `.github/workflows/ci.yml` will execute them once pushed to GitHub.
4. **74 files remain unformatted by `ruff format`** (deliberately deferred to keep security/reliability diffs small and reviewable).
5. **Live LLM (`NFR-07`) still fails:** `qwen2.5:1.5b` achieved only `7/30` usable drafts historically; keep `AI_PROVIDER=disabled` default and use the deterministic test-design engine offline.
6. **No independent human pilot validation (Layer C)** has been run yet; no productivity/ROI gains are claimed.
7. **Host RAM sits at `88–94%` on this 7.65 GB laptop**, leaving tight headroom for Chromium runs alongside an IDE.
8. **Remaining warning:** `StarletteDeprecationWarning: Using httpx with starlette.testclient is deprecated`.

---

## 6. Truthful Release-Readiness Verdict

**Verdict: Ready for independent technical review and supervised non-production local pilot — NOT yet ready for public `v1.2.0` release tag.**

Before tagging `v1.2.0`, complete: (a) one clean unbroken `pytest -m "not ollama"` pass (`145/145`), (b) push branch to GitHub and verify `.github/workflows/ci.yml` + `docker-smoke.yml` pass green (including `bandit` and `pip-audit`), (c) capture real Streamlit screenshots outside the sandbox into `docs/screenshots/`, and (d) keep `AI_PROVIDER=disabled` as default.
