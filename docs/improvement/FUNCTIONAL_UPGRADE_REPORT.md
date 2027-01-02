# TestPilot AI — Functional Testing Upgrade Report (P0 + P1)

- **Branch:** `feat/release-quality-hardening`
- **Baseline commit (Phase 0 audit artifacts):** `6a247e1`
- **Phase 1 (P0) commit:** `0b7c3c8` (`feat(workflows): add a11y crawling, ActionPlan v2 actions & rich failure evidence`)
- **Phase 2 (P1) commit:** `86a885f` (`feat(workflows): add read-only form discovery, no-JSON builder & requirement traceability`)
- **Phases 3–4 commit:** `88f2135` (`test(functional): add 15-scenario acceptance suite & blind dev/holdout evaluation`)
- **Release status:** NOT merged to `main`, NOT tagged `v1.2.0`, NOT deployed.
- **AI mode:** All deterministic functional features operate with `AI_PROVIDER=disabled`. `NFR-07` remains **`FAILED / EXPERIMENTAL`** (`qwen2.5:1.5b`).

---

## 1. Summary of Changes

### Phase 1 — P0: Functional Execution Improvements (`0b7c3c8`)
1. **Accessibility Integration in Auto-Explore**
   - `app/runners/site_crawler.py`: forwards `raw_scan.get("a11y")` in `pages_out` on every visited page.
   - `app/services/site_crawl_service.py`: executes `run_a11y_rules()` (filtered by `rule_exceptions`), persists `a11y_findings_count` + `AUTOMATED_A11Y_DISCLAIMER` on `Observation.observed_value_json`, and upserts findings with `classify_rule_to_category()`, `normalize_severity()`, and `normalize_confidence()`.
   - Strictly preserves `NetworkPolicyMode.READONLY_DISCOVERY` (zero form submissions).
2. **Extended Typed `ActionPlan` (`app/runners/contracts.py`, `app/runners/browser.py`)**
   - Added typed actions: `reload`, `clear`, `press` (allowlisted keys only: `ArrowDown`, `ArrowUp`, `Enter`, `Escape`, `Space`, `Tab`), `assert_not_visible`, `assert_not_text`, `assert_network_status` (requires `http_method`, `path_pattern`, `expected_status`), and `extract_text` (safe identifier `var_name` + optional `regex`).
   - Added in-memory cross-step variable substitution (`{{vars.NAME}}`) with dual secret protection:
     - `is_sensitive_var_name()` rejects credential/token/password/cookie/auth variable names at validation time.
     - `_SECRET_VALUE_RE` refuses extracting values resembling JWTs, `Bearer` tokens, or API keys at runtime.
   - Updated `MUTATING_ACTIONS` to `{"fill", "select", "check", "clear", "press"}`.
   - `assert_not_text` and `assert_not_visible` wait for page settle and **return `blocked` (`error_category="network"`) if the page returned HTTP ≥ 400 or failed to load** — preventing false passes on broken pages.
   - `assert_network_status` matches sanitized in-memory response metadata (`method`, `url`, `route`, `status_code`, `timestamp_utc` — no headers, cookies, or bodies) scoped to the approved origin/path allowlist since the previous navigation/click/press action.
   - Updated `export_playwright_python()` for all new actions.
3. **Rich Failed-Assertion Evidence (`app/services/browser_service.py`)**
   - Enriched `StepExecutionResult` with `current_url`, `timestamp_utc`, and `network_meta`.
   - Failed-assertion `Finding` records now embed expected vs. actual outcome, failed step index/action, sanitized URL, screenshot key, sanitized network metadata, UTC timestamp, workflow ID, linked requirement/test-case IDs, and generated `repro_steps_json`.
   - Preserves clear separation between assertion failures (`workflow.assertion` / `assertion_failure`) and runner/timeout/scope/network blocks (`workflow.blocked_<category>` / `runner_or_scope`).

### Phase 2 — P1: Form Discovery, No-JSON Visual Builder & Traceability (`86a885f`)
1. **Read-Only Structured Form Discovery (`app/runners/form_discovery.py`)**
   - Extracts forms, `method`, sanitized `action_path` (blocks cross-origin destinations), visible fields (`tag`, `type`, `name`, `id`, `accessible_name`, `placeholder`, `selector`, `required`, `min`, `max`, `minlength`, `maxlength`, `pattern`, `<select>` options), buttons, and links.
   - Operates strictly under `NetworkPolicyMode.READONLY_INSPECTION` (zero filling/submitting).
   - `suggest_draft_workflows()` builds reviewable draft `ActionPlan` suggestions with `requires_approval=True`, `unresolved_questions` reminding the tester to supply real expected behavior, and `secret_ref: "APP_PASSWORD"` placeholders for password inputs (never hardcoded credentials).
   - Exposed via `POST /api/v1/projects/{pid}/browser/discover-forms`.
2. **No-JSON Visual Workflow Builder (`ui/workflow_builder_helpers.py`, `ui/pages/9_Workflows.py`)**
   - Pure helper module supports add, remove, duplicate, move up/down, discovered element flattening, step summary formatting, and `ActionPlan` validation.
   - Rebuilt `ui/pages/9_Workflows.py` around a visual step-by-step editor with read-only form discovery picker, Requirement & Test Case linking, validation, save/reopen revisions, approval/replay, Python export, step-by-step evidence table, and failure screenshots.
   - Retains `Advanced: Raw JSON Mode` in a collapsed expander using the exact same `ActionPlan` schema.
3. **End-to-End Traceability**
   - Forward Alembic migration `c7a1f3e9b210_add_workflow_requirement_id.py` (from `ae347fb4fadc`) adds nullable `workflows.requirement_id` FK (`requirements.id`, `ON DELETE SET NULL`), reusing existing `workflows.case_id`.
   - Completes chain: `Requirement → Test Case → Workflow → Workflow Run → Finding → Bug Report`.
   - `GET /api/v1/projects/{pid}/workflows` returns `requirement_display_id`, `case_display_id`, `run_count`, and `finding_count`.
   - Bug CSV/XLSX exports (`app/services/exports.py`) now include `Linked Workflow` and `Linked Requirement` columns.
   - Verified upgrade → downgrade (`ae347fb4fadc` & `09d1f585463f`) → re-upgrade (`c7a1f3e9b210`) with data preservation in `tests/integration/test_migration_roundtrip.py`.

---

## 2. Database Migration Instructions

```powershell
# Verify current revision (expected head: c7a1f3e9b210)
.venv\Scripts\python.exe -m alembic current

# Upgrade an existing database safely (back up data/testpilot.db first)
.venv\Scripts\python.exe -m alembic upgrade head
```

Rollback (only on a disposable copy or after backup):
```powershell
.venv\Scripts\python.exe -m alembic downgrade ae347fb4fadc
```

---

## 3. Preserved Safety & Security Rails
- `AI_PROVIDER=disabled` remains the default; zero mandatory cloud APIs.
- Loopback-only (`127.0.0.1`), per-install bearer auth, cross-project `404` isolation.
- Non-overridable `ENABLE_TELEMETRY=false`, `ALLOW_PRODUCTION=false`, `EMERGENCY_CLEANUP_ENABLED=true`.
- Read-only discovery/inspection modes block POST/PUT/PATCH/DELETE, WebSockets, sendBeacon, and form submission.
- Single-use SHA-256 hash-bound workflow approvals consumed atomically before external actions.
- In-memory variable extraction prohibits secret names and token-like values; never persisted to SQLite, logs, or exports.
- Production memory safeguards remain enabled by default; no production thresholds were relaxed.
- Original `demo/sample_qa_site/app.py` was **not modified** — its defects remain intact for honest evaluation.

---

## 4. Honest Limitations
- **Not autonomous understanding:** Workflows are deterministic and require human-authored or human-reviewed expected results. TestPilot does **not** guess undocumented business rules.
- **Automated accessibility is structural only:** Does not guarantee full WCAG 2.1/2.2 compliance; manual keyboard and screen-reader testing remains required.
- **ARIA accessible-name quirk (`ACC-02`):** `get_by_role("alert", name=...)` requires `aria-label`/`aria-labelledby` in Chromium; plain `<p role="alert">Error</p>` must be targeted with `[role='alert']`.
- **Single-page form discovery:** `discover_forms_on_page()` inspects one approved URL at a time; dynamic JS-rendered multi-step wizards require manual navigation/inspection.
- **AI generation (`NFR-07`):** Still `FAILED / EXPERIMENTAL` (`7/30` usable on `qwen2.5:1.5b`).
- **External human pilot:** `0` external human pilot participants completed so far; automated acceptance suites do **not** substitute for external tester acceptance.
