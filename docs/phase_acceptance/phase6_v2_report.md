# TestPilot AI — SRS v2.0 Phase 6 Acceptance Report

**Phase**: Phase 6 — Supervised Intelligent Testing Agent (`P6-01`–`P6-10`)
**Date**: 27 December 2026
**Base commit**: `9b59b22` (`phase5: SRS v2.0 Bug Reporting & Personal QA Workspace (P5-01..P5-10)`)
**Migration**: `21ea7b1ec75c -> 09d1f585463f` (`phase6 supervised agent tasks and audit`) applied forward-only to `data/testpilot.db`
**Overall SRS v2.0 status**: **All 6 phases implemented and verified** on synthetic localhost targets (`AI_PROVIDER=disabled` deterministic path).

## 1. Delivered Components
- **Forward Alembic migration (`09d1f585463f`)**: Added `agent_tasks` and `agent_audit_events`.
- **Supervised agent service** (`app/services/agent_service.py`):
  - Word-boundary deterministic intent parser (`parse_task_intent`, `P6-01`) handling UI/text scan, input validation, API check, draft bug, report, regression, mixed QA, and clarify — requires no Ollama.
  - Strict allowlisted tool catalog (`ALLOWED_AGENT_TOOLS`, max `10` steps, `P6-02`): `scan_text_layout`, `run_input_matrix`, `send_api_request` (read-only `GET`/`HEAD` only), `get_observations`, `draft_bug`, `create_report`, `regression_recommend`.
  - Canonical SHA-256 `plan_hash` binding + single-use expiring approval (`P6-04`) consumed BEFORE executing any tool.
  - Bounded sequential orchestration (`P6-03`) honoring cancellation before every step, generating evidence-grounded `summary_json` (`observed_facts`, `asserted_outcomes`, `hypotheses_unverified`, `source_observation_ids`, `auto_confirmed_bugs=False`, `P6-06`).
  - Advisory regression recommendations (`P6-05`, `P6-07`, `auto_run=False`, `requires_approval=True`).
  - Full append-only `AgentAuditEvent` trail (`P6-09`) and review-only Python plan export (`P6-10`).
- **Gated API (`ENABLE_AGENT=true`)**: `app/api/agent_routes.py` (mounted in `app/main.py`; returns `503` when disabled).
- **Streamlit UI**: `ui/pages/15_Agent_Workspace.py` (Propose & Approve Plan, Tasks & Audit Trail, Regression Recommendations).
- **E2E Acceptance tests**: `tests/integration/test_phase6_agent_e2e.py` (`AT6-01`–`AT6-06`, real Playwright Chromium + real HTTPX + real DB).

## 2. Acceptance Matrix (`AT6-01` – `AT6-06`, Real Playwright + HTTPX)

| Test | Result | Observed Evidence |
|---|---|---|
| `AT6-01` Ambiguous/no-scope request | **PASS** | Returned `state="Needs Information"`, `plan=[]`, unresolved questions; execute denied (`400`) |
| `AT6-02` Approved multi-step orchestration | **PASS** | Executed `scan_text_layout` (Playwright) + `send_api_request` (HTTPX) + `regression_recommend` + `create_report`; `state="Completed"`, `4` logged steps, `>=2` obs IDs, `auto_confirmed_bugs=False`, `>=6` audit events, cross-project audit `404` |
| `AT6-03` Safety denials & replay protection | **PASS** | Unknown tool `run_shell` (`400`), external URL (`400`), mutating `DELETE` (`400`), wrong plan hash (`400`), consumed single-use approval replay (`400`) all blocked |
| `AT6-04` Cancel stops execution | **PASS** | Canceled task set `state="Canceled"` and blocked execute (`400`) |
| `AT6-05` Regression recommendations | **PASS** | Linked to real project findings (`auto_run=False`, `requires_approval=True`) |
| `AT6-06` Held-out 10-task intent benchmark | **PASS** | **`10/10` (`100%`)** deterministic intent accuracy (exceeds `>=8/10` target) |

## 3. Verification Results
- **`pytest -m "not ollama" -v --cov=app --cov-report=term-missing`**: **`77 passed, 1 deselected, 1 warning in 66.51s`** (**`89%` total coverage**, `6,403` stmts).
  - `app/api/agent_routes.py`: **`99%`**
  - `app/services/agent_service.py`: **`84%`**
- **`ruff check --ignore E501,UP047 app ui demo tests`**: **`All checks passed!`**
- **`mypy app`**: **`Success: no issues found in 62 source files`**.

## 4. Defect Found & Fixed During Phase 6
- **Substring false hits in intent parser (`AT6-06` caught `7/10` initially)**: `"ui"` matched inside `"requirement"`, `"field"` matched `"JSON fields"`, and `"report"` matched `"bug report"`. Switched `parse_task_intent()` to word-boundary regex (`\b...\b`), stripped `"bug/defect report"` phrases before checking standalone report keywords, and excluded `"json fields"` from `input_validation` — raising accuracy from `7/10` → **`10/10`**.
- **Mypy narrowing**: Narrowed `step.get("args")` to `dict[str, Any]` in `app/services/agent_service.py`.

## 5. Known Limitations
- **External company websites/APIs**: Only tested on the synthetic localhost fixture (`demo/sample_qa_site`) until authorized QA targets/credentials are provided.
- **Independent AI quality gate (`NFR-07`)**: Remains **`FAILED / EXPERIMENTAL`** for free-form small-model test-case generation (`qwen2.5:1.5b`, `7/30` usable in Phase 1B). Deterministic Phase 2–6 workflows and agent planning work completely offline without Ollama.
- See [ALL_PHASES_SUMMARY_AND_TEST_LOGS.md](../ALL_PHASES_SUMMARY_AND_TEST_LOGS.md) for the complete 6-phase record and verbatim test logs.
