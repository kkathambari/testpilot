# TestPilot AI — Limited Supervised Pilot Readiness Report

**Date**: 27 December 2026
**Commit baseline**: `a2d6b2f` (Release Candidate)
**Host hardware**: Windows x64 · **`7.65 GB` total RAM** · `4` logical CPUs · Python `3.12.13` · Playwright Chromium `161.0.8219.4` (v1260)
**Mode tested**: **`AI_PROVIDER=disabled`** (Ollama not required for deterministic browser, UI, input, or API testing)

> **Pilot Verdict**: **GO FOR LIMITED SUPERVISED PILOT** on **one authorized non-production website module** using [FIRST_PILOT_CHECKLIST.md](../FIRST_PILOT_CHECKLIST.md) and [MANUAL_VS_ASSISTED_COMPARISON_TEMPLATE.md](../MANUAL_VS_ASSISTED_COMPARISON_TEMPLATE.md).
> **NOT claimed**: Unrestricted daily-use or production readiness. External company targets remain untested until written scope approval is granted, and **free-form AI test-case generation (`NFR-07`) remains `FAILED / EXPERIMENTAL`**.

---

## 1. Real 30-Minute Persistent-Browser Stability Soak (`AI_PROVIDER=disabled`)
Raw telemetry: [eval/soak_30m_live_results.json](../../eval/soak_30m_live_results.json)
Command executed: `$env:PYTHONPATH="."; .venv\Scripts\python.exe scripts\run_stability_soak.py --minutes 30 --cycles 0 --sleep-s 10 --out eval\soak_30m_live_results.json`

- **Window**: `2026-12-27T14:39:45Z` → `2026-12-27T15:09:51Z` (**`1,807.72 s` = `30.13 min` wall**, **`172` full navigate → capture → scan cycles**)

| Metric | Measured Value |
|---|---|
| **Peak total system RAM** | **`7.25 GB` / `7.65 GB` (`94%`, min `0.41 GB` free)** |
| **System RAM start → before close → after close** | `7.12 GB` (`93%`) → `6.85 GB` (`89%`) → **`6.79 GB` (`88%`, `0.86 GB` free)** |
| **Browser-process memory (`4` Chromium procs)** | Cycle 1: `210.4 MB` · **Peak: `213.4 MB`** · Before close: `118.2 MB` |
| **Browser memory after closure** | **`0.0 MB` (`0` Chromium processes remaining)** |
| **Python RSS (API + Playwright controller)** | Start: `127.1 MB` · **Peak: `136.4 MB`** · Last cycle: `37.8 MB` · After close: `43.1 MB` |
| **Memory growth slope** | Python **`-0.577 MB/cycle`**, Browser **`-92.2 MB`** over 172 cycles (no leak; Windows trimmed idle working sets) |
| **Setup + Chromium launch latency** | `2,108 ms` (`2.11 s`) |
| **Full cycle latency (nav + capture + scan)** | Avg **`531.2 ms`** · **p95 `1,045.0 ms`** |
| **Scan latency (`scan-current`)** | Avg **`117.1 ms`** · **p95 `327.0 ms`** |
| **Stop + settle teardown** | `2,422 ms` (`2.42 s`) |
| **Total Python CPU time (30 min)** | **`19.14 s`** (~**`1.06%` of 1 CPU core**) |

> *Operational note on 8 GB RAM*: Host RAM reached `94%` (`0.41 GB` free) largely because the laptop started at `93%` (`7.12 GB` used by OS + editor/IDE background apps). TestPilot AI itself peaked at **`~350 MB` combined** (`136.4 MB` Python + `213.4 MB` Chromium). Closing extra tabs/apps before a headed pilot keeps comfortable headroom.

---

## 2. Reconciliation of Prior 15-Cycle Soak (`7.42 s` vs `300.5 ms/cycle`)
From [eval/stability_soak_results.json](../../eval/stability_soak_results.json):
- Sum of the 15 individual `cycle_ms` entries (`327 + 375 + 327 + 297 + 297 + 264 + 313 + 250 + 311 + 281 + 281 + 297 + 280 + 297 + 311`): **`4,508 ms` (`4.51 s`)** → `4,508 / 15 = 300.53 ms/cycle`.
- Explicit post-close settle (`time.sleep(1.5)`): **`1.50 s`**.
- Remaining overhead inside `wall_seconds` (FastAPI `TestClient` startup, project/env setup, persistent Chromium launch, session stop teardown): **`1.41 s`**.
- **Exact total**: `4.51 s + 1.50 s + 1.41 s =` **`7.42 s`** (outer process duration `~14 s` also included Python startup, Alembic fresh migration on `tmp_path`, and temp dir cleanup).

And for the new 30-minute run: `2.11 s` (launch) + `1,800.55 s` (172 cycles + `10 s` sleeps) + `2.42 s` (stop/settle) = `1,805.08 s` (+ `~2.64 s` fixture/temp cleanup = **`1,807.72 s`**).

---

## 3. Credential, Cookie, Session-State & Scope Enforcement Matrix
Verified via [tests/integration/test_pilot_security_matrix.py](../../tests/integration/test_pilot_security_matrix.py) (**2 consecutive PASS runs**) + prior [test_security_hardening.py](../../tests/integration/test_security_hardening.py):

| Control Verified | Result | Evidence |
|---|---|---|
| Password field value (`type="password"`) absent from capture, findings, and DB | **PASS** | `PILOT_SUPER_PW_SECRET_888` absent in DOM inventory, API JSON, and raw SQLite bytes |
| `Set-Cookie`, `X-API-Key`, `Cookie`, `Authorization` redacted in API Lab & DB | **PASS** | `API_COOKIE_SECRET_445566` and `API_KEY_SECRET_778899` absent in response & raw SQLite bytes |
| Session-state isolation across browser sessions | **PASS** | Cookie set in Session A (`SESSION_COOKIE_SECRET_112233`) was **`NONE`** in fresh Session B after stop/restart |
| External `<iframe>`, `<img>`, `fetch()` & `window.open()` popup blocked | **PASS** | `scope_blocked` events logged (`>= 2`); popups auto-closed by `page.on("popup", lambda p: p.close())` |
| Out-of-scope 302 redirect blocked pre-DNS | **PASS** | Navigate to `/redir-outside` returned HTTP **`400`** |
| Human confirmation preserved before promoting defect | **PASS** | All findings created by live scans remain `status="NEW"` until explicit human review |
| Atomic single-use approval under 5 concurrent threads | **PASS** | `test_atomic_single_use_api_approval_under_concurrency`: exact 1× `200`, 4× `400` |
| Screenshot redaction caveat *(honest limit)* | **Documented** | Password inputs render visually masked (`•••`) by the browser, **but plaintext tokens rendered openly on screen are captured verbatim in screenshots** — avoid exposing live secrets in visible UI |

---

## 4. Pilot Execution Tools
- **One-module checklist**: [docs/FIRST_PILOT_CHECKLIST.md](../FIRST_PILOT_CHECKLIST.md)
- **Manual vs. Assisted comparison template**: [docs/MANUAL_VS_ASSISTED_COMPARISON_TEMPLATE.md](../MANUAL_VS_ASSISTED_COMPARISON_TEMPLATE.md)
- **Windows install & `.env` guide**: [docs/WINDOWS_INSTALL_GUIDE.md](../WINDOWS_INSTALL_GUIDE.md)
- **Daily tester guide**: [docs/DAILY_TESTER_GUIDE.md](../DAILY_TESTER_GUIDE.md)
- **Limitations & troubleshooting**: [docs/LIMITATIONS_AND_TROUBLESHOOTING.md](../LIMITATIONS_AND_TROUBLESHOOTING.md)
