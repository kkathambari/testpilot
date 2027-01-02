# TestPilot AI — Functional Acceptance & Blind Evaluation Report

- **Date:** 2 January 2027
- **Mode:** `AI_PROVIDER=disabled` (100% deterministic)
- **Hardware context:** Windows 10/11 x64, `7.65 GB` RAM (idle host pressure `87–91%` during evaluation runs)
- **Machine-readable artifacts:**
  - `eval/functional_acceptance_results.json` (`scripts/run_functional_acceptance_suite.py`)
  - `eval/functional_blind_eval_results.json` (`scripts/run_functional_blind_eval.py`)

---

## 1. 15-Scenario Practical Functional Acceptance Suite

Executed against **both** unmodified `demo/sample_qa_site/app.py` (clean mode, defects intact) and a separate working persistent shop variant defined inside `scripts/run_functional_acceptance_suite.py`.

### Initial Run vs. Corrected Run (Full Transparency)
- **Initial run:** `19` records — `TP=4, TN=13, FP=1, FN=0, NEEDS_REQUIREMENT_CLARIFICATION=1, Evidence=19/19 (100%)`.
  - Root cause of `FP=1` (`ACC-02`): test script used `locator={"by": "role", "role": "alert", "value": "Invalid credentials"}`. In Chromium, `<p role="alert">Invalid credentials</p>` has no accessible name without `aria-label`/`aria-labelledby`, so Playwright matched 0 elements.
- **Corrected run (`ACC-02` changed to `css: [role='alert']`):** `19` records — **`TP=4, TN=14, FP=0, FN=0, NEEDS_REQUIREMENT_CLARIFICATION=1, Evidence=19/19 (100%)`**.
  - Total duration: `45.94s` (initial run), Python RSS `87.0 → 97.9 MB`.

| ID | Scenario | Target | Ground Truth | Outcome | Class | Note |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| ACC-01 | Successful login | `sample_qa_site` | PASS | pass | TN | Redirects to `/dashboard` |
| ACC-02 | Invalid login rejected | `sample_qa_site` | PASS | pass | TN | Corrected locator `[role='alert']` |
| ACC-03 | Valid order creation confirmation | `sample_qa_site` | PASS | pass | TN | Confirmation renders |
| ACC-04a | Order persistence after navigation | `sample_qa_site` | DEFECT | fail | TP | Defect caught: order missing on `/orders` |
| ACC-04b | Order persistence after navigation | working variant | PASS | pass | TN | Order persisted |
| ACC-05a | Order persistence after reload | `sample_qa_site` | DEFECT | fail | TP | Defect caught after `reload` |
| ACC-05b | Order persistence after reload | working variant | PASS | pass | TN | Order persisted after `reload` |
| ACC-06 | Negative quantity (`-5`) | `sample_qa_site` | PASS | pass | TN | HTML5 `min=1` blocks browser submit; server-side POST still accepts `-5` |
| ACC-07 | Quantity min=1 / max=99 boundaries | working variant | PASS | pass | TN | Both accepted |
| ACC-08 | Existing product search (`laptop`) | `sample_qa_site` | PASS | pass | TN | Returns `Sample Laptop Pro` |
| ACC-09a | Exact title search (`Sample Laptop Pro`) | `sample_qa_site` | DEFECT | fail | TP | Defect caught: hardcoded `{"laptop","sample"}` |
| ACC-09b | Exact title search (`Sample Laptop Pro`) | working variant | PASS | pass | TN | Substring search works |
| ACC-10 | Nonexistent product search | `sample_qa_site` | PASS | pass | TN | Returns `No products found` |
| ACC-11 | Empty search behavior | `sample_qa_site` | UNSPECIFIED | pass | `NEEDS_REQUIREMENT_CLARIFICATION` | SRS does not specify expected behavior |
| ACC-12 | Form submission network assertion | `sample_qa_site` | PASS | pass | TN | `POST /orders/create == 200` |
| ACC-13 | Cross-step variable extraction | working variant | PASS | pass | TN | Extracted `ORD-xxxx` reused after `reload` |
| ACC-14a | Negative text assertion (healthy page) | working variant | PASS | pass | TN | Passed after page settle |
| ACC-14b | Negative text assertion (HTTP 404) | working variant | BLOCKED_EXPECTED | blocked | TN | Refused to false-pass on 404 |
| ACC-15 | Auto-Explore accessibility detection | working variant | DEFECT | fail | TP | Detected `missing_lang`, `img_missing_alt`, `missing_label` |

---

## 2. Separate Dev & Held-Out Blind Evaluation

Two **completely unseen domains** with zero Sample Shop QA hardcoding (`eval/functional_blind_eval_results.json`):
- **Total duration:** `38.22s`, Python RSS `46.5 → 30.2 MB`, host RAM `91%`.

### A. Read-Only Form Discovery & Draft Workflow Suggestions
| Metric | Result |
| :--- | :--- |
| Pages scanned | `2` (`/borrow` + `/tickets/new`) |
| Forms discovered | `2` |
| Draft suggestions generated | `2` |
| Valid `ActionPlan` schema rate | `2/2` (`100%`) |
| Requires human approval | `2/2` (`100%`) |
| Password uses `secret_ref` placeholder | `1/1` (`100%`) |
| Includes `unresolved_questions` | `2/2` (`100%`) |
| Blocked read-only violations | `0` |

### B. Functional Workflow Execution Metrics
| Split | Domain | Total | TP | TN | FP | FN | Blocked/Unsupported | Precision | Recall | F1 | Evidence Complete | Median Latency |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Dev** | Library Catalog | 5 | 2 | 3 | 0 | 0 | 0 | **1.00** | **1.00** | **1.00** | 100.0% | 1,390 ms |
| **Held-Out (Blind)** | Support Ticket Portal | 8 | 4 | 4 | 0 | 0 | 0 | **1.00** | **1.00** | **1.00** | 100.0% | 1,891 ms |

> [!NOTE]
> High precision/recall on synthetic blind fixtures demonstrates that **deterministic execution and assertions work accurately when given valid locators and explicit expected outcomes**. It does **not** mean TestPilot can autonomously discover unspecified business defects without human-reviewed expectations. Small sample sizes (`n=5` dev, `n=8` held-out) should be expanded as real pilot projects provide more domains.

---

## 3. Remaining Caveats
- Sample sizes are modest (19 acceptance records, 5 dev, 8 held-out).
- Synthetic localhost apps do not cover SPAs with complex shadow DOMs, iframes, CAPTCHAs, or slow corporate VPN latency.
- External human usability testing of the new Visual Workflow Builder has **not yet been conducted**.
