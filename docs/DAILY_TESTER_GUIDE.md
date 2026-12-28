# TestPilot AI — Daily Manual Tester Guide

This guide covers everyday website, UI/text, input, API, and defect-reporting workflows on a Windows laptop with **`AI_PROVIDER=disabled`** (fast, deterministic, zero hallucinations).

---

## 1. Set Up Your Project & Authorized Target
1. Open **Project Settings** (`1_Project_Settings.py`) → create a project (e.g., `SHOPQA`).
2. Register an **authorized non-production environment** (`local`, `dev`, `qa`, or `staging`). Production and unknown environments are blocked automatically.
3. Add a build label (e.g., `v2.4.0-qa`).

> **Rule**: Never point TestPilot AI at a company site or production API without explicit written scope authorization.

---

## 2. Test an Authenticated Website (Persistent Live Browser)
1. Open **Website Inspector** (`8_Website_Inspector.py`).
2. Select your authorized environment, keep **Launch Persistent Live Browser** checked, **uncheck** *Run Headless* to see the visible Chromium window, confirm scope, and click **Start Session**.
3. Log in manually inside the opened Chromium window using an approved test account. *(No personal cookies are loaded, and passwords are never saved.)*
4. Navigate normally to any screen inside the approved origin.
5. Back in TestPilot AI (without closing or reloading the browser):
   - **Capture Current Live Page** — saves read-only DOM inventory, screenshot, and sanitized console/network errors.
   - **Scan Text & UI on Live Page** — runs deterministic text anomaly checks (preserving Tamil/Unicode/currency/trademarks) and DOM layout/broken-image/a11y checks.
   - **Check Field Without Reloading** — runs benign non-submitting input validation (`valid`, `blank`, `whitespace`, boundaries, Unicode).
6. Click **Close Browser & Release RAM** when finished (verified to reclaim ~266 MB on 8 GB Windows).

### Optional: Reuse Staging Login State (In-Memory Only, `v1.1.0`)
- While logged in inside an active non-production (`local`, `dev`, `qa`, `staging`) session on **Website Inspector**, click **Save staging login state (in-memory only)**.
- The store holds Playwright `storage_state()` strictly in process RAM (never written to SQLite, disk, logs, or exports), auto-expires after `AUTH_STATE_TTL_SECONDS` (default 4 h), and wipes on clear, restart, or emergency memory cleanup.
- Check **Reuse saved staging login state** (unchecked by default) when starting a session, checkpoint capture, **Workflows** replay, **UI & Text Checks** scan, or **Input Validation** matrix. Production and unknown environments are always denied.

---

## 3. Multi-Viewport & Visual Baseline Checks
1. Open **UI & Text Checks** (`11_UI_Text_Checks.py`).
2. Select viewports (`1440×900`, `768×1024`, `390×844`) and run a **Quick & Responsive Scan**.
3. To ignore intentional brand punctuation (e.g., `SampleShop™` or `Special!! Deal`), add an entry under **Rule Exceptions & Allowlist**.
4. Approve a clean screenshot as a **Visual Baseline** (optionally mask dynamic regions like timestamps/order IDs with `[x1, y1, x2, y2]`) and compare subsequent builds to get a red pixel-diff overlay.

---

## 4. Validate Form Fields Safely (Non-Submitting)
1. Open **Input Validation** (`12_Input_Validation.py`).
2. Enter observed HTML attributes or approved business rules (`required`, `minlength`, `maxlength`, `min`, `max`).
3. Click **Preview Matrix** to inspect the finite benign inputs, then **Run Non-Submitting Check**.
4. Form submission is intentionally blocked here — use **Workflows** (`9_Workflows.py`) with explicit dual mutation approval when submitting synthetic records.

---

## 5. Test APIs & Import/Sync Postman v2.1 or OpenAPI 3.x / Swagger 2.0
1. Open **API Lab** (`13_API_Lab.py`) → **Import / Sync (Postman & OpenAPI)**.
2. Upload a **Postman v2.1** `.json` collection **or** an **OpenAPI 3.0/3.1 / Swagger 2.0** `.json` spec statically (zero scripts run, zero external `$ref` fetches, sensitive headers and security schemes converted to named `secret_ref` placeholders).
3. Select an existing **Target Collection** to perform an **idempotent re-sync** — new endpoints are added and templates updated while your existing assertions and custom headers are preserved (`Added / Updated / Unchanged / Warnings` summary).
4. Or click **Fetch OpenAPI JSON from staging URL** to pull a spec JSON directly from an approved non-production environment (strictly guarded with `follow_redirects=False` and a 2 MB size cap).
5. Add explicit typed assertions (`status_eq`, `header_exists`, `header_eq`, `json_valid`, `json_exists`, `json_type`, `json_eq`, `json_count_eq`, `json_count_gte`, `duration_lt_ms`).
6. Enter any required Bearer/Basic token into the ephemeral password box (never saved in DB or exported), then click **Approve & Send Single Request**.
7. Compare two builds under **Run History & Compare** and download redacted formula-safe CSV reports.

---

## 6. Triage Findings, Draft Bugs & Daily Reports
1. Open **Reports & Workspace** (`14_Reports_and_Workspace.py`).
2. Filter the **Unified Findings Inbox** (`NEW`, `NEEDS_REVIEW`, `CONFIRMED`, `REJECTED`).
3. Click **Convert to Draft Bug** — observed values and evidence are copied verbatim, missing expectations say `"Needs clarification"`, and `suspected_cause` remains blank (never invented).
4. Review **Dashboard Metrics**: heuristic findings are always separated from asserted `PASS`/`FAIL` counts and requirement coverage.
5. Under **Daily / Weekly Report**, enter your date range, timezone (`Asia/Kolkata`), and optional work notes to generate a copyable Markdown summary or CSV.
6. Run **Create Verified Backup Archive** regularly to snapshot SQLite + attachments with SHA-256 manifest verification.

---

## 7. Supervised Agent & Experimental AI Notice
- **Agent Workspace** (`15_Agent_Workspace.py`): lets you describe a task in plain English, preview the exact allowlisted steps & SHA-256 plan hash, approve once, run deterministically, and inspect the append-only audit trail. Works completely offline without Ollama.
- **Test Design AI Drafts** (`3_Test_Design.py`): **EXPERIMENTAL** — small local CPU models (`qwen2.5:1.5b`) did not pass the `NFR-07` quality gate (`7/30` usable). Always review drafts manually before approving.
