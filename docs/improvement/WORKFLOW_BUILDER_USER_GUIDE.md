# Visual Workflow Builder — Tester User Guide

The **Visual Workflow Builder** (`Workflows` page in the TestPilot sidebar) lets manual QA testers build, validate, save, approve, and run multi-step deterministic browser checks **without writing JSON or code**, while keeping `AI_PROVIDER=disabled`.

---

## 1. Quick Start (No JSON Required)

1. Select your **Active Project** in the sidebar.
2. Open **Workflows** (`ui/pages/9_Workflows.py`).
3. *(Optional)* Expand **Discover Forms & Elements (Read-Only, Zero Submissions)**:
   - Choose your approved non-production environment and in-scope URL.
   - Click **Discover Forms (Read-Only)**. TestPilot never fills or submits forms during discovery.
   - Review the discovered draft suggestions and click **Load into Builder** to copy steps into the editor. Always verify the real expected behavior before saving!
4. Fill in **Workflow Title**, and optionally link a **Requirement** (`REQ-xxx`) and **Test Case** (`TC-xxx`) for end-to-end traceability.
5. Configure steps in **Workflow Steps**:
   - Use **+ Add Step**, **↑ / ↓** reorder, **Dup**, and **Del**.
   - If you ran Form Discovery, use **Quick-pick from discovered elements** to fill typed locators automatically.
6. Click **Validate Plan** to check the exact backend `ActionPlan` schema.
7. Click **Save Workflow** (or **Save New Revision** when editing an existing workflow).

---

## 2. Supported Typed Actions

| Action | Purpose | Notes |
| :--- | :--- | :--- |
| `navigate` | Go to a relative path (e.g. `/orders`) | Enforces approved origin & path allowlist |
| `reload` | Reload current page | Used to verify data persistence across reloads |
| `fill` | Type into an input | Supports `{{vars.NAME}}` or runtime `secret_ref` |
| `clear` | Clear an input field | Mutating action |
| `select` | Select a `<select>` option | Mutating action |
| `check` | Check a checkbox | Mutating action |
| `click` | Click a button or link | Fails closed if locator matches 0 or >1 elements |
| `press` | Press an allowlisted key | `Enter`, `Escape`, `Tab`, `ArrowDown`, `ArrowUp`, `Space` |
| `wait_for` | Wait for element visibility | Bounded by step timeout |
| `extract_text` | Capture non-sensitive text into `{{vars.NAME}}` | Optional regex capture group; blocks secrets/tokens |
| `assert_visible` | Verify element is visible | Assertion failure creates `FND-xxx` |
| `assert_not_visible` | Verify element is hidden/absent | Blocks (won't false-pass) if page returned HTTP ≥ 400 |
| `assert_text` | Verify container includes text | Supports `{{vars.NAME}}` |
| `assert_not_text` | Verify container does NOT include text | Blocks if page failed to load cleanly |
| `assert_url` | Verify URL contains substring | Checks sanitized URL |
| `assert_count` | Verify element count equals number | Exact match |
| `assert_value` | Verify input field value | Exact match (redacted) |
| `assert_network_status` | Verify HTTP method + path status code | Uses sanitized in-memory metadata only |

---

## 3. Approving & Running Safely

1. Expand a saved workflow under **Saved Workflows & Traceability**.
2. Notice the traceability badge: `REQ: REQ-001 | TC: TC-001 | Runs: N | Findings: M`.
3. Select the **Target Environment** (production/unknown environments are always blocked).
4. Check **Allow mutating actions** only if the workflow uses `fill`, `select`, `check`, `clear`, or `press` and the environment permits mutations.
5. Optionally check **Reuse saved staging login state** (in-memory only, non-production).
6. Click **Approve Plan** (generates a single-use SHA-256 hash-bound approval).
7. Click **Run Approved Replay**.

---

## 4. Reviewing Evidence & Traceability

- Under **Recent Workflow Runs**, expand any run to inspect the step-by-step table (`current_url`, `timestamp_utc`, `error_category`, sanitized `network_meta`) and failure screenshots.
- Failed assertions automatically create a candidate **Finding** (`workflow.assertion`) linked to the run, with expected/actual text, URL, UTC timestamp, network metadata, screenshot key, and reproduction steps.
- Blocked runs (timeouts, missing locators, HTTP 404 before negative text check, scope blocks) are labeled **`workflow.blocked_<category>`** so they are never confused with confirmed application defects.
- When you export bugs to CSV/XLSX, `Linked Workflow` and `Linked Requirement` columns are populated automatically.

> **Tip:** Need raw JSON? Open **Advanced: Raw JSON Mode** at the bottom of the builder — it validates against the exact same schema.
>
> **Locator Tip:** In Chromium, `<p role="alert">Error</p>` without `aria-label` has no accessible name; prefer CSS `[role='alert']` for plain alert banners.
