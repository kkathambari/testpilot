# Functional Pilot Reproduction Results — Sample Shop QA

**Date:** 2027-01-02
**Target:** `demo/sample_qa_site/app.py` (default **`clean`** mode — identical to Codespaces default)
**TestPilot AI config:** `AI_PROVIDER=disabled`, `ENABLE_BROWSER=true`, `ENABLE_UI_CHECKS=true`
**Demo app modified?** **NO** (defects preserved intact for audit accuracy)
**Raw JSON evidence:** [eval/functional_capability_audit_results.json](../../eval/functional_capability_audit_results.json)

---

## Phase 2 — Direct Ground-Truth Reproduction

| Check | Request / Action | Expected (Realistic Contract) | Actual Response | Classification |
|---|---|---|---|---|
| **Login positive control** | `POST /login` (`qa.tester@example.test` / `DemoPass123!`) → `GET /dashboard` | `303 /dashboard`, cookie set, authenticated text | `303 /dashboard`, `fixture_session` cookie set, `"Authenticated synthetic session"` rendered | **PASS (True Positive Control)** |
| **Order creation confirmation** | `POST /orders/create` (`customer_name="Acme Audit Corp"`, `quantity=3`) | Confirmation shows created order | HTTP `200`, `"Saved Acme Audit Corp (qty 3)."` | **PASS (confirmation only)** |
| **Order persistence across navigation** | `GET /orders` after `POST /orders/create` | Newly created order (`Acme Audit Corp`) appears in `/orders` | HTTP `200`, **only hardcoded `ORD-1001` present**; `"Acme Audit Corp"` absent | **CONFIRMED DEMO DEFECT (intentional simplification)** |
| **Negative quantity server validation** | `POST /orders/create` (`customer_name="BadQtyCorp"`, `quantity=-5`) | Rejected (HTML declares `min="1" max="99"`) | HTTP `200`, **`"Saved BadQtyCorp (qty -5)"`** accepted | **CONFIRMED DEMO DEFECT (missing server-side validation)** |
| **Search: `"laptop"`** | `GET /search?q=laptop` | Matches `Sample Laptop Pro` | `matched=true` | **PASS (positive control)** |
| **Search: `"sample"`** | `GET /search?q=sample` | Matches `Sample Laptop Pro` | `matched=true` | **PASS (positive control)** |
| **Search: `"Sample Laptop Pro"`** | `GET /search?q=Sample+Laptop+Pro` | Exact returned product title MUST match itself | **`empty_msg=true` (`"No products found"`)** | **CONFIRMED DEMO DEFECT (hardcoded keyword set `{"laptop","sample"}`)** |
| **Search: `"widget"` / `"phone"`** | `GET /search?q=widget`, `phone` | Expected if catalog contains them *(no catalog exists in fixture)* | `"No products found"` | **UNSPECIFIED / DEMO LIMITATION (no catalog)** |
| **Search: `"nonexistent-xyz-999"`** | `GET /search?q=nonexistent-xyz-999` | `"No products found"` | `"No products found"` | **PASS (negative control)** |

*(Bonus static observation: `demo/sample_qa_site/app.py:221` interpolates `value="{query_val}"` without HTML escaping — synthetic fixture only.)*

---

## Phase 3 — TestPilot AI Actual Results vs Ground Truth

| Workflow / Mode | Executed Actions | Assertions Evaluated | Outcome | Finding Auto-Created? | Ground-Truth Matrix |
|---|---|---|---|---|---|
| **Auto-Explore (`site_crawler.py`, read-only GET)** | Navigated `7` routes (`/`, `/login`, `/dashboard`, `/orders`, `/orders/create`, `/search`, `/orders/sample`); `0` fills, `0` clicks, `0` submits | DOM text/layout/console/network checks (`no a11y rules`, `no functional assertions`) | `7/7` HTTP `200`, **`0` findings** | **NO (`0`)** | **FALSE NEGATIVE** for both order persistence & search defects *(expected limitation of read-only crawler — HTTP 200 is NOT functional verification)* |
| **Workflow Replay `WF-001` — Order Create & Persistence** (`allow_mutations=true`) | `navigate /orders/create` → `fill Customer Name` → `fill Quantity=3` → `click Save` → `assert_text created-summary` → `navigate /orders` → `assert_text main` | Step 5: `"Saved Acme Audit Corp (qty 3)."` (PASS); Step 7: `"Acme Audit Corp"` on `/orders` (**FAIL**) | **`FAIL`** | **YES (`FND-001`, `workflow.assertion`, `assertion_failure`)** | **TRUE POSITIVE** |
| **Workflow Replay `WF-002` — Search Exact Title `"Sample Laptop Pro"`** | `navigate /search` → `fill Keyword="Sample Laptop Pro"` → `click Search` → `assert_text main` | Step 4: `"Sample Laptop Pro"` in results (**FAIL** — actual `"No products found"`) | **`FAIL`** | **YES (`FND-002`, `workflow.assertion`, `assertion_failure`)** | **TRUE POSITIVE** |
| **Workflow Replay `WF-003` — Search `"laptop"`** | `navigate /search` → `fill "laptop"` → `click Search` → `assert_text search-results` | `"Sample Laptop Pro"` visible | **`PASS` (4/4)** | **NO** | **TRUE NEGATIVE** |
| **Workflow Replay `WF-004` — Search `"nonexistent-xyz-999"`** | `navigate /search` → `fill "nonexistent-xyz-999"` → `click Search` → `assert_text search-empty` | `"No products found"` visible | **`PASS` (4/4)** | **NO** | **TRUE NEGATIVE** |

### Ground-Truth Confusion Summary
- **Auto-Explore alone:** `0 TP`, `0 FP`, **`2 FN`** (order persistence + search), `0` functional assertions run.
- **Typed Workflow Replay (`WF-001..WF-004`):** **`2 TP`**, `0 FP`, `0 FN`, **`2 TN`** — both confirmed defects caught deterministically with `AI_PROVIDER=disabled` and zero false positives!
- **Untested via TestPilot UI without hand-authoring JSON:** All 4 workflows required calling the API (or pasting raw JSON into `9_Workflows.py`). Server-side negative quantity check (`POST /orders/create` `qty=-5`) is currently untested unless a user manually builds a workflow or API Lab request.
