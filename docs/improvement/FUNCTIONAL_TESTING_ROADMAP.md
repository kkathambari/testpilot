# Functional Testing Transformation Roadmap — TestPilot AI

**Date:** 2027-01-02
**Baseline:** `feat/release-quality-hardening` (`ff74793`)
**Core Principle:** **Extend** TestPilot's existing typed workflow engine (`app/runners/contracts.py`, `app/runners/browser.py`, `app/services/browser_service.py`) rather than rewriting or duplicating components. Keep everything **100% deterministic with `AI_PROVIDER=disabled`**, compatible with Windows 8 GB RAM / GitHub Codespaces, and preserving all SSRF, auth, redaction, memory, and single-use approval rails.

---

## Target Architecture (Extending Existing Layers)

```mermaid
flowchart LR
    REQ[Requirements & Test Cases] --> BUILD[Guided Workflow Builder / Form-to-Plan]
    DOM[Form Discovery Schema] --> BUILD
    BUILD --> PLAN[Typed ActionPlan v2]
    PLAN --> APR[Single-Use SHA-256 Approval]
    APR --> RUN[Playwright Workflow Runner]
    RUN --> ASS[Functional + Persistence + Network Assertions]
    ASS --> FND[Finding + Masked Screenshot + HAR Metadata]
    FND --> BUG[Evidence-Grounded Draft Bug]
```

---

## Prioritized Implementation Roadmap

### P0 — Close Existing Functional & Crawler Blind Spots (Small, High ROI)
1. **Add `run_a11y_rules()` into `app/services/site_crawl_service.py`**
   - *Gap:* `site_crawl_service.py` omits accessibility rules that `inspections_service.py` already runs.
   - *Acceptance criterion:* Crawling `/pilot/a11y` produces the same `6` `a11y.*` rules as single-page scan.
2. **Extend `WebActionStep` (`app/runners/contracts.py`) & `_execute_step()` (`app/runners/browser.py`):**
   - Add safe typed actions: `reload`, `press` (allowlisted keys: `Enter`, `Escape`, `Tab`), `clear`, `assert_not_text`, `assert_not_visible`, `assert_network_status` (capture HTTP status + JSON path of last matching XHR/fetch/document request inside scope).
   - *Acceptance criterion:* Unit + Playwright E2E tests verify `reload`, `press("Enter")`, `assert_not_text`, and `assert_network_status` without arbitrary JS or weakened scope guards.
3. **Add explicit cross-step variable extraction (in-memory only, redacted):**
   - Optional `extract_regex` / `extract_text` step storing a value into `{{vars.order_id}}` solely for that workflow run (never persisted in plaintext if matching secret patterns).
   - *Acceptance criterion:* Create record → extract ID → `reload` / `navigate /orders` → `assert_text {{vars.order_id}}` passes on persistent app and **fails** on non-persistent app with screenshot.

### P1 — Turn Auto-Explore & Forms Into Guided Functional Workflows (No Raw JSON!)
4. **Structured Form Discovery (`app/runners/ui_runner.py` + `site_crawler.py`):**
   - During read-only crawl/capture, extract structured form metadata (`action`, `method`, fields with `name`, `label`, `type`, `required`, `min`, `max`, `minlength`, `maxlength`, submit button locator). **Do NOT auto-submit forms during read-only crawl.**
   - *Acceptance criterion:* Inspecting `/orders/create` and `/search` yields reviewable form schemas usable to pre-fill workflow steps.
5. **Guided No-JSON Workflow Builder in `ui/pages/9_Workflows.py`:**
   - Replace raw-JSON-only authoring with a step-row builder (Pick discovered form/element → choose action → enter test value → choose assertion → save as typed `ActionPlan` → single-use approve → run). Retain raw JSON editor in an Advanced expander.
   - *Acceptance criterion:* A tester can build and execute `WF-001` (Order Create & Persistence) and `WF-002` (Search Exact Title) in `<= 2 min` without typing JSON.
6. **Requirement & Test-Case Traceability Link (`Workflow.requirement_id` / `Workflow.test_case_id`):**
   - Forward Alembic migration adding nullable `requirement_id` and `test_case_id` FKs to `workflows` + `1-click "Create Workflow from Case"` button in `4_Test_Cases.py`.
   - *Acceptance criterion:* Failed workflow run auto-links the failed `Finding` and draft `Bug` back to the exact `Requirement` & `TestCase` revision in reports and exports.

### P2 — Reusable Functional Verification Templates (Order Persistence & Search Correctness)
7. **Persistence Check Template:**
   - Guided 1-click template: `Fill & Submit → Confirm Message → Reload / Navigate List → Assert Present (positive) / Assert Removed (delete)`.
   - *Acceptance criterion:* Deterministically flags `POST /orders/create` non-persistence in Sample Shop QA (`FND-001`) when run with explicit mutation approval.
8. **Search Contract Matrix Template:**
   - Parameterized deterministic runner testing: exact returned title, lowercase/uppercase token, partial substring, leading/trailing whitespace, empty query, and synthetic nonexistent token (plus server-side negative boundary check on forms like `quantity=-5`).
   - *Acceptance criterion:* Deterministically detects Sample Shop QA's `"Sample Laptop Pro"` search failure (`FND-002`) and passes `"laptop"` / `"nonexistent-xyz-999"`.
9. **Evidence-Grounded Bug Draft Enrichment:**
   - Auto-populate `steps`, `expected`, `actual`, failure screenshot, last in-scope network status/URL (redacted), and linked `Requirement`/`TestCase` ID into draft bugs created from failed `workflow.assertion` findings.
   - *Acceptance criterion:* Converting `FND-001` produces a complete, redacted, reproducible bug draft with zero fabricated causes.

### P3 — Optional AI-Assisted Workflow Planning (Strictly Behind Approval)
10. **AI Draft-to-ActionPlan Proposal (Experimental, Opt-In):**
    - When `AI_PROVIDER=ollama` is enabled, propose draft `ActionPlan` steps using **only** discovered form schemas and requirement text (validated strictly by Pydantic `ActionPlan`, never auto-approved, never auto-executed).
    - *Acceptance criterion:* Zero shell/JS execution; invalid locators/out-of-scope paths rejected server-side; disabled gracefully when `AI_PROVIDER=disabled`.

---

## Security & Resource Guardrails (Non-Negotiable Across All Phases)
- **Read-only crawl stays strictly read-only:** Forms are *discovered*, never *submitted*, under `READONLY_DISCOVERY`.
- **Single-use SHA-256 approvals remain mandatory** before any `AUTHORIZED_MUTATION` workflow execution.
- **SSRF, redirect abort (`max_redirects=0`), project/env isolation, secret redaction, and memory safeguards** remain active and unchanged.
- **No production mutation:** `ALLOW_PRODUCTION=false` stays hard-enforced.
- **Low-RAM friendly:** Single Chromium context (`NFR-03`); sequential execution; works identically in Windows 8 GB RAM and GitHub Codespaces (`2-core / 8 GB`).

## Optional Demo App Follow-Up (Separate Task — Do Not Hide Audit Defects!)
Keep the current non-persistent/hardcoded behavior documented as **regression test fixtures** (or add an explicit `?mode=persistent` / catalog toggle in a *separate* PR after approval so both passing and failing ground-truth behaviors can be tested side-by-side without removing the current audit defects).
