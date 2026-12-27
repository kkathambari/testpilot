# TestPilot AI — SRS v2.0 Phase 5 Acceptance Report

**Phase**: Phase 5 — Intelligent Bug Reporting and Personal QA Workspace (`P5-01`–`P5-10`)
**Date**: 27 December 2026
**Base commit**: `45637ff` (`phase4: SRS v2.0 API Testing Laboratory (P4-01..P4-10)`)
**Migration**: None required (reused existing `suites`, `suite_cases`, `runs`, `run_cases`, `bugs`, `bug_links`, `bug_events`, `findings`, `observations` tables)
**Phase 6 status**: **Not started** (awaiting product owner review & approval)

## 1. Delivered Components
- **Domain service** (`app/services/reporting_service.py`):
  - Unified project-isolated Findings Inbox (`P5-01`) combining browser, UI text/layout, field matrix, and API findings with status/category/rule/build/search filters.
  - Deterministic Finding → Draft Bug conversion (`P5-02`, `P5-03`) — works fully offline with AI disabled; mirrors exact observed values; writes `"Needs clarification — no approved expectation recorded."` when expectation is missing; leaves `suspected_cause` blank; links via `BugLink`.
  - Polarity-aware duplicate bug suggestions (`P5-07`) — prevents opposite-polarity bugs (`"Valid email accepted"` vs `"Invalid email accepted"`) from being suggested as duplicates.
  - Test Suites & Immutable-Snapshot Runs (`P5-05`, `P5-06`) — snapshots `CaseRevision` at run creation (using `preconditions_json`, `steps_json`, `expected_summary`); enforces `FAIL` requires `actual_result` and `BLOCKED`/`SKIPPED` require `reason`; `retry_run_case()` adds `attempt_no + 1` without overwriting prior attempts; `complete_run()` blocks if any latest case is `NOT_RUN`.
  - Deterministic Dashboard Metrics & Coverage (`P5-08`) — calculates `completion_pct` and `pass_rate_pct` (zero denominators return `"N/A"`); strictly separates heuristic `findings` from asserted `PASS`/`FAIL` outcomes and requirement coverage.
  - Timezone-accurate Daily/Weekly QA Reports (`P5-09`) — converts IANA timezone date bounds to UTC, outputs structured JSON, copyable Markdown, and UTF-8 BOM formula-safe CSV.
  - Online SQLite Backup & Staged Verification (`P5-10`) — uses `sqlite3.Connection.backup()`, packages attachments + SHA-256 `manifest.json` into zip, extracts safely (path-traversal guarded) to a disposable staged directory, verifies all SHA-256 hashes and `PRAGMA integrity_check == 'ok'`.
- **Gated API (`ENABLE_REPORTING=true`)**: `app/api/reporting_routes.py` (mounted in `app/main.py`; returns `503` when disabled).
- **Streamlit UI**: `ui/pages/14_Reports_and_Workspace.py` (Dashboard Metrics, Unified Findings → Bug, Runs & Retest, Daily/Weekly Report, Backup & Verify).
- **Acceptance tests**: `tests/integration/test_phase5_workspace.py` (`AT5-01`–`AT5-05`).

## 2. Acceptance Matrix (`AT5-01` – `AT5-05`, AI Disabled)

| Test | Result | Observed Evidence |
|---|---|---|
| `AT5-01` Unified inbox & Finding → Draft Bug conversion | **PASS** | Cross-project inbox returned `[]`; UI finding with `expected=None` created Draft Bug with `"Needs clarification"` and blank `suspected_cause`; API finding preserved `"Field 'id' must exist [source: approved_api_contract]"` |
| `AT5-02` Redacted / formula-safe CSV export | **PASS** | Tester note `=CMD\|' /C calc'!A0` escaped as `'=CMD` in exported CSV |
| `AT5-03` Exact deterministic metrics (`5` checks: `2` pass, `1` fail, `1` blocked, `1` not run) | **PASS** | `pass_rate_pct == 66.7`, `completion_pct == 80.0`, heuristic `findings.total == 2` kept separate from pass/fail, zero-denominator coverage rendered `"N/A"`; `FAIL` without actual and `BLOCKED` without reason rejected (`422`); completing with `NOT_RUN` rejected (`409`) |
| `AT5-04` Retest attempt history & polarity-aware bug duplicates | **PASS** | `retry` created `attempt_no=2` preserving attempt 1; completing after pass updated latest-attempt metrics to `100.0%`; `"Valid email accepted"` did NOT suggest `"Invalid email accepted"` as duplicate |
| `AT5-05` Daily report, timezone accuracy & online backup/verify | **PASS** | Report generated for `Asia/Kolkata` with exact counts; backup zip extracted to staged dir verified `verified=True` and `integrity_check="ok"` |

## 3. Verification Results
- **`pytest -m "not ollama" --cov=app --cov-report=term-missing`**: **`74 passed, 1 deselected, 1 warning in 62.02s`** (**`89%` total coverage**, `6,017` stmts).
  - `app/api/reporting_routes.py`: **`98%`**
  - `app/services/reporting_service.py`: **`86%`**
  - `app/main.py`: **`87%`**
- **`ruff check --ignore E501,UP047 app ui demo tests`**: **`All checks passed!`**
- **`mypy app`**: **`Success: no issues found in 60 source files`**.

## 4. Issue Found & Fixed During Phase 5
- **`CaseRevision.preconditions` attribute mismatch**: Mypy caught that `CaseRevision` uses `preconditions_json` rather than `preconditions`. Fixed at `app/services/reporting_service.py:349`.

## 5. Known Limitations & Next Step
- **XLSX multi-sheet daily report export**: Existing Phase 1 CSV/XLSX exports remain intact; Phase 5 added Markdown + formula-safe CSV summary reports (XLSX daily-summary sheet can be added as a lightweight polish).
- **Independent AI quality gate (`NFR-07`)**: Remains **`FAILED / EXPERIMENTAL`** (unchanged; Phase 5 works fully without Ollama).
- **Recommended next & final phase**: **Phase 6 — Supervised Intelligent Testing Agent (`P6-*`)** — natural-language task planning, bounded tool orchestration across existing deterministic Phase 2–5 tools, explicit approval before every external action, and comparative regression recommendations.
