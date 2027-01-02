# Functional Testing Capability Audit — TestPilot AI

**Date:** 2027-01-02
**Branch / Baseline:** `feat/release-quality-hardening` (`ff74793`)
**Scope:** Audit & planning only — zero production code or demo app modifications performed.
**Evidence JSON:** [eval/functional_capability_audit_results.json](../../eval/functional_capability_audit_results.json)

---

## Executive Summary

During hands-on pilot testing in GitHub Codespaces, TestPilot's **Auto-Explore** visited all **7** pages of Sample Shop QA, observed HTTP `200` on every page, and reported **`0` findings**.

This audit independently reproduced that exact result — **and** tested TestPilot's **existing Typed Workflow Replay** against the same app:
- **Both suspected issues are genuine functional/fixture defects** in `demo/sample_qa_site/app.py` (default `clean` mode):
  1. `POST /orders/create` displays `"Saved {customer_name} (qty {quantity})."` but **never persists the order**; `GET /orders` always renders only hardcoded `ORD-1001`.
  2. `GET /search` hardcodes only exact keywords `{"laptop", "sample"}`; even searching the exact displayed product title `"Sample Laptop Pro"` returns `"No products found"`.
- **TestPilot's existing Workflow Engine ALREADY caught both defects** when given explicit typed `ActionPlan` steps (`FND-001` and `FND-002`, both `workflow.assertion` / `assertion_failure` with screenshots).
- **Auto-Explore missed both defects by design** — it is a strictly read-only HTTP `GET` page inspector that never fills forms, clicks buttons, follows `?query=` variants, or asserts business outcomes.

**Bottom line:** TestPilot is **already capable** of deterministic multi-step functional execution at the runner/API level, **but its workflow authoring, requirement-to-execution bridge, and persistence/network assertion primitives are disconnected or missing**, forcing testers to hand-write raw JSON plans.

---

## Capability Matrix (Exact Code Evidence)

Status legend:
- **Fully implemented and verified** — works end-to-end with code & reproduced test evidence.
- **Implemented but not verified** — code exists, not yet verified across target scenarios.
- **Partially implemented** — exists with material functional or UX gaps.
- **Missing** — not implemented.
- **Broken** — implemented but demonstrably defective.

| Capability | Status | Exact Source Path & Line Refs | Evidence / Gap |
|---|---|---|---|
| **Form discovery & field identification** | **Partially implemented** | `app/runners/ui_runner.py` (`PHASE3_SCAN_SCRIPT`), `ui/pages/8_Website_Inspector.py:201-225` | Captures DOM inventory counts (inputs, buttons, links) and runs single-field checks, but does **not** extract structured form schemas (`action`, `method`, fields, constraints) into draft workflows. |
| **Input filling & button clicking** | **Fully implemented and verified** | `app/runners/contracts.py:15-26, 48-96`, `app/runners/browser.py:373-429` | Verified live in `WF-001..WF-004` (`fill`, `click`, `select`, `check`, `wait_for`). **Gap:** no `press` (Enter), `hover`, `clear`, or `reload` actions. |
| **Multi-step functional workflows** | **Partially implemented** | `app/runners/browser.py:521-615`, `app/services/browser_service.py:873-1025`, `ui/pages/9_Workflows.py:52-130` | Runner/API/single-use approval replay works end-to-end (`WF-001..WF-004`). **Gap:** no UI step builder or recorder; testers must hand-edit raw JSON in `9_Workflows.py`; no cross-step variable extraction (e.g., capture created Order ID for reload check). |
| **Expected-result assertions** | **Partially implemented** | `app/runners/contracts.py:28-30`, `app/runners/browser.py:430-480` | Supports `assert_visible`, `assert_text`, `assert_url`, `assert_count`, `assert_value`. **Missing:** `assert_not_text`, `assert_not_visible`, `assert_text_equals`, `assert_regex`, `assert_network_status`, `assert_json_response`, `assert_persisted`. |
| **Data persistence verification** | **Partially implemented** | `app/runners/browser.py:320-355` (`navigate` works) | Possible today *only* by hand-authoring a follow-up `navigate` + `assert_text` step (`WF-001` caught missing order persistence!). **Missing:** first-class `reload` / `assert_persisted` primitive and extracted-ID tracking. |
| **Search result validation** | **Partially implemented** | `app/runners/browser.py:440-455` (`assert_text`) | Works manually when tester writes explicit positive/negative workflows (`WF-002`, `WF-003`, `WF-004`). **Missing:** parameterized search-contract runner (exact title, partial token, case-insensitive, empty, nonexistent). |
| **Network response inspection** | **Partially implemented** | `app/runners/browser.py` (`_attach_listeners`), `app/services/site_crawl_service.py:185-290` | Records `console_error`, `page_error`, `network_error` events (non-2xx) into findings on crawl. **Missing:** asserting specific HTTP status codes/JSON payloads triggered by a browser UI step (e.g., asserting `POST /orders/create` returned `201` with an order ID). |
| **State verification across page reloads** | **Missing (first-class action)** | `app/runners/contracts.py:14-26` | No `reload` action in `WebActionName`. Workaround: `navigate` to same `path` (cannot verify reload preserving query/state seamlessly). |
| **Requirement-to-execution traceability** | **Partially implemented** | `app/db/models/browser.py` (`Workflow`), `app/services/cases.py`, `app/ai/test_design.py` | Requirements link to `TestCase` drafts (`100%` traceability). **Gap:** `Workflow` has **no** foreign key or UI link to `Requirement` or `TestCase`; test cases cannot convert directly into runnable `ActionPlan`s. |
| **Automatic evidence collection** | **Fully implemented and verified** | `app/runners/browser.py:595-610`, `app/services/browser_service.py:970-998` | Automatically captures masked PNG screenshot on every `fail` or `blocked` workflow step, stores atomically, and attaches `evidence_key` to `Finding`. |
| **Functional failure-to-bug conversion** | **Fully implemented and verified** | `app/services/browser_service.py:1001-1017`, `app/services/reporting_service.py` (`bug-draft`) | Failed workflows auto-create `Finding` (`rule_id="workflow.assertion"`, `category="assertion_failure"`, `severity="High"`, `confidence="asserted"`) which converts to draft bug via `POST /findings/{id}/bug-draft`. |
| **Auto-explore accessibility checks** | **Missing (in crawler)** | `app/services/site_crawl_service.py:217-269` vs `app/services/inspections_service.py:294` | `inspections_service.py` runs `run_a11y_rules()`, **but `site_crawl_service.py` omits it completely**, creating inconsistent coverage between Website Scan and Auto-Explore. |
| **Auto-explore query-string preservation** | **Partially implemented / limitation** | `app/runners/site_crawler.py:86-92` (`canonical_crawl_key`) | Intentionally strips query strings to avoid crawling secret URL params; **side effect:** prevents exploring `/orders/sample?mode=flawed` or `/search?q=...`. |

---

## Root Cause Analysis (Why Codespaces Auto-Explore Found `0` Issues)

All **6** verified root causes explain the Codespaces observation completely:

1. **Auto-Explore is strictly read-only GET inspection (`site_crawler.py:194`):** Enforces `NetworkPolicyMode.READONLY_DISCOVERY`, which blocks `POST`/`PUT`/`PATCH`/`DELETE` and form submissions and never clicks buttons. Functional defects behind submit actions are structurally unreachable by design.
2. **Sample Shop QA defaults to `clean` mode (`demo/sample_qa_site/app.py:23-26, 61`):** Without `QA_SITE_MODE=flawed` or `?mode=flawed`, all 7 pages omit the seeded text/layout/broken-image flaws and return HTTP `200`.
3. **Query parameters stripped in crawler (`site_crawler.py:86-92`):** Even if a link carried `?mode=flawed` or `?q=widget`, `canonical_crawl_key()` removes query parameters before crawling.
4. **Disconnected Requirement/Case → Workflow UX:** Existing `TestCase` generation (`3_Test_Design.py`) outputs human-readable prose steps, while `9_Workflows.py` accepts only hand-written JSON `ActionPlan`s. Testers running Auto-Explore never automatically trigger `WF-001..WF-004`.
5. **Missing functional assertion & reload primitives:** `WebActionName` (`contracts.py:14-26`) lacks `reload`, `press`, `assert_not_text`, `assert_not_visible`, `assert_network_status`, and cross-step variable extraction.
6. **Note on `AI_PROVIDER=disabled`:** Having AI disabled did **not** cause the miss — deterministic Playwright workflow execution caught both defects with `AI_PROVIDER=disabled` (`FND-001`, `FND-002`).
