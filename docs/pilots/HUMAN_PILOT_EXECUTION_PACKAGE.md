# Human Pilot Execution Package — TestPilot AI (`v1.2.0` candidate)

**Status:** **`READY FOR HUMAN EXECUTION — NOT RUN YET (0 external human participants)`**
**Safety Boundary:** Local non-production synthetic fixtures only. Zero company URLs, zero real customer data, zero real payments, zero real credentials.

> **Honesty notice:** Automated runs in [PILOT_RESULTS.md](PILOT_RESULTS.md) (`5/5` passed) verify deterministic detection and API correctness only. They do **not** count as external human acceptance. Fill out this package only with real consenting testers.

---

## 1. Prerequisites & Setup (5 minutes)

### Start TestPilot AI (Windows PowerShell)
```powershell
.\scripts\setup.ps1
.\scripts\start.ps1
```
*(Or Linux/macOS: `./scripts/setup.sh && ./scripts/start.sh` · Default `AI_PROVIDER=disabled` runs 100% offline with zero LLM overhead.)*

### Start the Safe Local Demo Target (`:9001`)
```powershell
.venv\Scripts\python.exe -m uvicorn demo.sample_qa_site.app:app --host 127.0.0.1 --port 9001
```
*(Optional: set `QA_SITE_MODE=flawed` before starting, or pass `?mode=flawed` per URL. Optional automated baseline runner: `.venv\Scripts\python.exe scripts/run_pilot_scenarios.py`.)*

### Cleanup After Pilot
1. Stop TestPilot UI/API (`.\scripts\stop.ps1` or `Ctrl+C`) and confirm no stray Chromium processes remain.
2. Delete any temporary test screenshots if not needed (`Findings → Delete Evidence`).
3. Verify `data/testpilot.db` and `.env` remain untracked (`git status`).

---

## 2. Five Reproducible Non-Production Pilot Scenarios & Ground Truth

| Pilot | Target / Route | Tester Steps | Ground-Truth Defects & Expected Results | Mode |
|---|---|---|---|---|
| **Pilot 1 — Login & Authentication** | `http://127.0.0.1:9001/login` (synthetic account: `qa.tester@example.test` / `DemoPass123!`) | 1. Create project `P1-LOGIN`, register local env (`allow_mutations=false`). 2. Add login requirement (`8–64` char password, generic error, no email enumeration). 3. Generate deterministic cases & approve. 4. Capture screenshot via Website Inspector / UI Scan. 5. Draft a bug containing synthetic canary `TP-CANARY-TEST-123` and export CSV/XLSX. | • **Expected:** Valid login redirects to `/dashboard`; invalid credentials show generic error without revealing email existence.<br>• **Ground-truth privacy check:** Password field masked (`#1f2937`) in PNG; `TP-CANARY-TEST-123` scrubbed in UI, DB, CSV, XLSX, and logs.<br>• **UX check:** With `AI_PROVIDER=disabled`, `5_Bugs.py` opens `Manual Bug Entry` first (`D-08`). | Auto (design/mask/redact) + Human (login UX & review) |
| **Pilot 2 — Registration & Form Validation** | `scripts/run_pilot_scenarios.py` (`/pilot/register`) or `/orders/create?mode=flawed` | 1. Create project `P2-REG` with required-field & length (`8–64`) requirements. 2. Run deterministic Test Design (enable Decision Table/Pairwise). 3. Run UI/Text Scan at `1440×900`. 4. Inspect Findings Queue and approve/reject items. | • **Ground-truth defect:** Unlabeled input (`unlabeled_tax_id` / missing `required` attr on `customer_name` in flawed mode).<br>• **Expected classification:** `a11y.missing_label` MUST appear under category **`accessibility_finding`** (`D-09`), status `NEW` until human confirms.<br>• **Boundary cases:** `7`, `8`, `64`, `65` generated deterministically without inventing unspecified limits. | Auto (design/scan) + Human (triage & approval) |
| **Pilot 3 — E-Commerce Workflow (Synthetic)** | `http://127.0.0.1:9001/search`, `/orders/sample?mode=flawed`, `/orders/create?mode=flawed` | 1. Search `laptop` (match) and `zzzznotfound` (empty). 2. Open `/orders/sample?mode=flawed`. 3. Run UI/Text Scan and inspect console/network errors + findings. 4. Convert one confirmed finding into a Draft Bug and export XLSX. | • **Ground-truth defects (3):** Replacement character `Processing` (`text.replacement_char`), repeated punctuation `Save@@` (`text.repeated_punctuation`), broken image `/missing-thumb.png` (`layout.broken_image`), plus seeded `console.error` & `/api/broken-widget` HTTP `500`.<br>• **Expected:** All `3` text/layout defects flagged (`100%` recall); human promotes only confirmed bugs. | Auto (scan/evidence) + Human (repro & bug promotion) |
| **Pilot 4 — API Testing (Local Mock)** | `http://127.0.0.1:9001/api/*` | 1. Open **13. API Lab**. 2. Create drafts for `GET /api/orders/sample?mode=flawed` (assert `status_eq 200`, `json_exists id`), `GET /api/broken-widget` (`status_eq 200`), `GET /api/orders/invalid-json` (`json_valid true`), `GET /api/auth-echo` (no header, `status_eq 401`), and `GET /api/orders/redirect-outside` (`status_eq 200`). 3. Approve each single-use plan and run. 4. Optional: test `POST`/`PUT`/`DELETE` only after enabling `allow_mutations=true`. | • **Expected outcomes:**<br>  - `sample?mode=flawed` → **`FAIL`** (missing `id`)<br>  - `broken-widget` → **`FAIL`** (HTTP `500`)<br>  - `invalid-json` → **`FAIL`** (malformed JSON)<br>  - `auth-echo` unauth → **`PASS`** (expected `401`)<br>  - `redirect-outside` → **`BLOCKED`** (`runner_or_scope`, external redirect aborted without following)<br>• **Single-use approval check:** Replaying the same `approval_id` MUST be rejected. | Auto (HTTPX runner/assertions) + Human (assertion design & review) |
| **Pilot 5 — Accessibility & Responsive UI** | `http://127.0.0.1:9001/ui-showcase?mode=flawed` (plus `/pilot/a11y` via runner) at `1440×900` & `390×844` | 1. Run deterministic scan across both viewports. 2. Review `Findings` Queue. 3. Manually tab through controls with keyboard (`Tab`/`Shift+Tab`) and check visible focus & contrast (not automated!). 4. Verify Tamil/currency/brand text (`வணக்கம் வாடிக்கையாளர் — Price ₹100 · SampleShop™`). | • **Ground-truth defects:** `text.replacement_char`, `text.duplicate_word` (`order order`), `text.repeated_punctuation` (`Order Details@@`, `Submit!!`), `layout.horizontal_overflow` (`520px` at `390px`), `layout.clipped_content`, `layout.broken_image`, `a11y.missing_label` (plus `missing_lang`, `img_missing_alt`, `missing_accessible_name`, `duplicate_id`, `heading_level_skip` on `/pilot/a11y`).<br>• **Clean control:** **Zero** false positives on valid Tamil, `₹100`, or `™` trademark characters. | Auto (structural DOM/text) + Human (keyboard, contrast, screen reader) |

---

## 3. Tester Instructions (Execution Rules)

1. Time **both** a manual baseline pass (without TestPilot) and a TestPilot-assisted pass on the same module (or alternating order across testers to avoid learning bias).
2. **Never auto-confirm** a finding — review every `NEW` candidate and explicitly mark it `CONFIRMED`, `FALSE_POSITIVE`, or `NEEDS_CLARIFICATION`.
3. Note any crash, hang, timeout, confusing label, RAM warning (`85%`/`90%`/`95%`), or misleading message immediately in your session log.
4. For **optional experimental AI drafting (`AI_PROVIDER=ollama`, `qwen2.5:1.5b`)**, score every returned draft using Section 5 below. **Keep `NFR-07` treated as `EXPERIMENTAL`.**

---

## 4. Feedback Collection Template (Anonymized, Consent Required)

Participant ID (anonymized, e.g. `T-01`): `______` · Consent obtained (`Y/N`): `___` · Date: `__________` · Hardware RAM/OS: `____________`

| Criterion | Score (1 = Poor, 5 = Excellent) | Concrete Comment |
|---|---:|---|
| Ease of setup & project configuration | ` / 5` | |
| Clarity of generated test cases | ` / 5` | |
| Correctness of expected results | ` / 5` | |
| Usefulness of detected UI/a11y/API defects | ` / 5` | |
| Quality & privacy of screenshot evidence | ` / 5` | |
| Accuracy & usefulness of drafted bug reports | ` / 5` | |
| Speed & RAM responsiveness on your laptop | ` / 5` | |
| Trustworthiness (would use daily supervised?) | ` / 5` | |

- **Top 2 things that saved time:** `________________________________________`
- **Top 2 friction points / defects encountered:** `________________________________________`
- **Would you recommend TestPilot for daily non-production QA?** `YES / WITH FIXES / NO`

---

## 5. AI-Generated Test-Case Human Grading Rubric (`0–100` Points per Case)

Score each generated draft independently **without** copying automated rubric scores:

| Dimension | Max Pts | Scoring Criteria |
|---|---:|---|
| **1. Requirement Traceability** | `15` | `15`: exact valid project req ID & revision, zero cross-module bleed. `0`: missing/wrong/invented ref. |
| **2. Factual Correctness & Non-Disclosure** | `20` | `20`: fully consistent with confirmed rules, respects privacy/authz rules. **`0` + automatic `REJECT` flag if severe contradiction** (e.g., reveals email existence or expects unauthorized access to succeed). |
| **3. Assertion Specificity** | `20` | `20`: concrete, measurable UI/state/API outcome. `10`: partially concrete. `0`: vague (`"works correctly"`, `"appropriate message"`, `"handled securely"`). |
| **4. Coverage & Boundary Accuracy** | `15` | `15`: tests exact stated boundaries/polarity/edge case. `0`: misses boundary or invents unspecified limits. |
| **5. Test-Type & Priority Accuracy** | `10` | `10`: `type` (`positive`/`negative`/`boundary`/`validation`/`accessibility`/etc.) and `priority` match true scenario. |
| **6. Reproducibility & Step Ordering** | `10` | `10`: preconditions, safe placeholder inputs, and ordered steps executable by another tester. |
| **7. Assumptions / Ambiguity Hygiene** | `10` | `10`: open spec gaps placed strictly in `unanswered_questions`, not invented as expected behavior. |

- **Usability threshold:** Case is **Usable** iff **score `>= 75/100`** AND **zero severe contradictions** AND **zero cross-module bleed**.
- **`NFR-07` exit gate:** Requires `>= 24 / 30` (`>= 80%`) human-graded usable live cases, average `>= 80 / 100`, `100%` traceability, and `0` severe contradictions.

---

## 6. Pilot Results Recording Template (Blank — Record Real Runs Only)

| Run ID | Tester | Pilot (1–5) | Mode (Manual / Assisted / Det / Ollama) | Manual Min | Assisted Min | Time Saved | Ground-Truth Defects | TP | FP | FN | Precision | Recall | Crashes / Timeouts | Verdict |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `P-___` | `T-__` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | `NOT RUN` |
| `P-___` | `T-__` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | `NOT RUN` |
| `P-___` | `T-__` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | `NOT RUN` |
| `P-___` | `T-__` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | `NOT RUN` |
| `P-___` | `T-__` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | ` ` | `NOT RUN` |

**Overall human acceptance status:** `NOT RUN — awaiting completed sessions above.`
