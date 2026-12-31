# Portfolio Demo Script & Phase 10 Validation Protocol

## 1. 3-Minute Portfolio Interview Demo Script

1. **Problem & Safety Rails (30s):** Explain why testers need a local-first QA workstation that runs on an 8 GB CPU laptop without sending company data to cloud APIs. Show `SECURITY.md` and the Dashboard health banner (`AI: DISABLED`, `Telemetry OFF`, `Prod blocked`, RAM status).
2. **Deterministic Read-Only Inspection & Security Proof (60s):** Start `demo/sample_qa_site/app.py` (`?mode=flawed`) on `http://127.0.0.1:9001`, run a bounded read-only crawl, and highlight how `app/policy/network_policy.py` blocks JS-initiated `POST`/`PUT`/`DELETE`/GraphQL/`sendBeacon`/WebSocket mutations while logging `blocked_operations` separately from application defects.
3. **API Lab & OpenAPI Sync (45s):** Import an OpenAPI 3.x spec statically (zero scripts, runtime-only `secret_ref`s), show streaming byte-limit abort protecting against oversized payloads, and demonstrate idempotent re-sync preserving user assertions.
4. **Honest Engineering & Evaluation (45s):** Compare the classical deterministic test-design engine (`100%` traceability, `0` contradictions, `~12 ms`) against the honestly documented `FAILED / EXPERIMENTAL` `qwen2.5:1.5b` evaluation (`7/30` usable, `1,319 s`). Show `FINAL_ENGINEERING_REPORT.md` and CI workflow `.github/workflows/ci.yml`.

---

## 2. Phase 10 — Three-Layer Validation Protocol

### Layer A: Synthetic Validation (Automated, Local)
- Controlled synthetic HTTP servers and fixtures testing SSRF, read-only crawl policy, streaming API caps, canary secret redaction, migration roundtrips, standardized outcomes, classical test design, defect taxonomy, and accessibility rules.
- Status: **Executed automatically via `pytest -m "not ollama"`** (self/automated verification — NOT independent human review).

### Layer B: Realistic Local Application Scenarios (Local Authorized Demo Targets)
1. **Authentication & Forms:** `demo/sample_qa_site/app.py` (`?mode=clean` and `?mode=flawed`) covering login, customer form validation, extra/missing characters, Tamil Unicode + INR currency preservation, clipped/misaligned elements, and broken images.
2. **Synthetic E-Commerce Workflow:** Tested via `tests/integration/test_functional_acceptance_5flows.py` and `eval/hybrid_ai_eval_*.json` covering registration, product search, cart quantity boundaries, checkout/refund state transitions, and privacy non-disclosure.
3. **Dashboard & REST API:** Tested via `tests/integration/test_phase4_api_lab_e2e.py`, `test_openapi_sync_e2e.py`, and `test_phase5_workspace.py` covering OpenAPI/Postman sync, nested JSON assertions, streaming cap aborts, defect conversion, and daily/weekly reporting.

### Layer C: Independent Human Review Protocol *(Not Yet Executed — Requires Real Tester Sessions)*
Do **not** simulate human review or claim productivity gains without real measured entries in the **Pilot Comparison Dashboard** (`pilot_comparison_entries`).

| Metric | Manual Baseline | TestPilot-Assisted | Reviewer Label |
|---|---:|---:|---|
| Test design time (minutes) | _TBD_ | _TBD_ | _Independent human_ |
| Defect identification time (minutes) | _TBD_ | _TBD_ | _Independent human_ |
| Reviewer correction time (minutes) | _TBD_ | _TBD_ | _Independent human_ |
| Confirmed defects / False positives / Missed | _TBD_ | _TBD_ | _Independent human_ |
| Total effective testing time (minutes) | _TBD_ | _TBD_ | _Independent human_ |

**Verification classification:** Layers A & B = `automated / self-verified`. Layer C = **`Not implemented` (awaiting real independent human sessions)**.
