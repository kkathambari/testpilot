# TestPilot AI — Complete Build Summary (All 6 Phases) & Verbatim Test Logs

**Product**: TestPilot AI — Local-first AI-assisted website & API QA workstation (`E:\Test pilot`)
**Specification**: SRS v2.0 (superseding SRS v1.0 release order; Phases 1–6 complete)
**Environment**: Windows 10/11 x64 · Python `3.12.13` (`uv` `.venv`) · Playwright Chromium `161.0.8219.4` (v1260) · SQLite WAL · Loopback `127.0.0.1`
**Date**: 27 December 2026
**Database revision**: `09d1f585463f (head)` (`data/testpilot.db`, git-ignored; pre-SRS-v2.0 backup at `data/backups/testpilot_backup_20261227_125700.db`)
**Full test run log**: [phase_acceptance/final_test_run_log.txt](phase_acceptance/final_test_run_log.txt)

---

## 1. Git Commit & Migration Timeline

| Stage | Commit | Alembic Migration | Primary Scope |
|---|---|---|---|
| **Baseline (Pre-SRS v2.0)** | `35a48ad` | `3bb1f99e3a66` | Foundation + original Phase 1 + Phase 1B (`FR-101`–`FR-110`, strict schema, contradiction checks, polarity-aware duplicate benchmark, Ollama adapter) |
| **Phase 1 (SRS v2.0)** | `7a2cd8f` | *(none)* | `P1-01`–`P1-08`: domain-neutral `v3.1` prompt, programmatic numeric boundaries, cross-module bleed detection, batch size `2`, incomplete-batch reporting, experimental AI warnings |
| **Phase 2 — Website Testing Engine** | `dd4d429` | `e48de3e61c1b` | `P2-01`–`P2-10`: Playwright Chromium runner, pre-DNS redirect scope guard, read-only DOM inspector, workflows, single-use hash-bound approvals, findings review queue, synthetic fixture |
| **Phase 3 — UI, Text & Input Validation** | `f59ac8a` | `5a29894e88fe` | `P3-01`–`P3-10`: text anomaly rules preserving Tamil/Unicode/currency/trademarks, responsive layout (`1440×900`, `768×1024`, `390×844`), Pillow visual diff + masks, non-submitting field matrix, rule exceptions & fingerprint deduplication |
| **Phase 4 — API Testing Laboratory** | `45637ff` | `21ea7b1ec75c` | `P4-01`–`P4-10`: typed assertions (`bool` vs `int`, empty → `observed`), static Postman v2.1 importer, bounded HTTPX runner, pre-redirect guard, runtime-only secrets & redaction, browser-obs → draft, run compare, formula-safe CSV |
| **Phase 5 — Bug Reporting & Workspace** | `9b59b22` | *(none — reused schema)* | `P5-01`–`P5-10`: unified Findings inbox, deterministic Finding → Draft Bug, polarity-aware duplicate bugs, suites & snapshot runs with retry, exact metrics separating findings from asserted outcomes, timezone reports, online backup + staged SHA-256/`PRAGMA integrity_check` |
| **Phase 6 — Supervised Testing Agent** | *(pending commit)* | `09d1f585463f` | `P6-01`–`P6-10`: word-boundary intent parser, allowlisted finite tool catalog (max 10 steps), canonical plan-hash single-use approval, sequential orchestration across Phases 3–5, cancel support, advisory regression recommendations, append-only audit trail, review-only export |

---

## 2. Architecture & Capability Flags

All modules are gated in `.env` (returning HTTP `503 capability_unavailable` when disabled), bind strictly to `127.0.0.1`, require per-install bearer auth, enforce cross-project `404` isolation, and work completely offline with `AI_PROVIDER=disabled`.

| Phase | Capability Flag | Key Backend Files | Streamlit UI Pages | Acceptance Report |
|---|---|---|---|---|
| Phase 1 | Always enabled (AI optional) | `app/ai/*`, `app/services/{cases,ai_tasks,projects,sources_reqs,bugs,exports}.py`, `app/api/routes.py` | `Home.py`, `ui/pages/1–7` | [phase1_v2_report.md](phase_acceptance/phase1_v2_report.md) |
| Phase 2 | `ENABLE_BROWSER=true` | `app/runners/{contracts,policy_adapter,browser_inspect,browser}.py`, `app/services/browser_service.py`, `app/api/browser_routes.py` | `8_Website_Inspector.py`, `9_Workflows.py`, `10_Findings.py` | [phase2_v2_report.md](phase_acceptance/phase2_v2_report.md) |
| Phase 3 | `ENABLE_UI_CHECKS=true` | `app/inspections/{text_rules,ui_rules,visual_diff,input_cases}.py`, `app/runners/ui_runner.py`, `app/services/inspections_service.py`, `app/api/inspections_routes.py` | `11_UI_Text_Checks.py`, `12_Input_Validation.py` | [phase3_v2_report.md](phase_acceptance/phase3_v2_report.md) |
| Phase 4 | `ENABLE_API_LAB=true` | `app/inspections/api_assertions.py`, `app/runners/{postman_import,api}.py`, `app/services/api_lab_service.py`, `app/api/api_lab_routes.py` | `13_API_Lab.py` | [phase4_v2_report.md](phase_acceptance/phase4_v2_report.md) |
| Phase 5 | `ENABLE_REPORTING=true` | `app/services/reporting_service.py`, `app/api/reporting_routes.py` | `14_Reports_and_Workspace.py` | [phase5_v2_report.md](phase_acceptance/phase5_v2_report.md) |
| Phase 6 | `ENABLE_AGENT=true` | `app/services/agent_service.py`, `app/api/agent_routes.py` | `15_Agent_Workspace.py` | [phase6_v2_report.md](phase_acceptance/phase6_v2_report.md) |

### Hard Security & Safety Rails (Enforced Across All Phases)
- `ENABLE_TELEMETRY=false`, `ALLOW_PRODUCTION=false` (hard-enforced non-overridable validators).
- Loopback-only API (`127.0.0.1:8000`), UI (`127.0.0.1:8501`), and Ollama (`127.0.0.1:11434`).
- Production & unknown environments denied across browser, UI scans, field matrices, API Lab, and agent plans.
- Pre-DNS redirect abort in Playwright (`route.fetch(max_redirects=0)`) and `follow_redirects=False` manual scope checks in HTTPX.
- Single-use SHA-256 hash-bound approvals consumed **before** executing external actions (replay blocked).
- Secrets substituted only in-memory at execution time; headers (`authorization`, `cookie`, `x-api-key`) and exact secret values redacted from logs, excerpts, DB, and exports.
- Spreadsheet formula-injection escaping (`'=` / `'+` / `'-` / `'@`) on CSV/XLSX exports.
- Zero arbitrary shell, JS, Python, or AI-generated code execution.
- Backup verification extracts to a disposable staged directory with zip path-traversal guard, SHA-256 manifest validation, and `PRAGMA integrity_check`.

---

## 3. Per-Phase Verification Progress & Live AI Benchmark Status

| Phase | Offline Test Run Result | Total App Coverage | Ruff | mypy | Notable Defects Caught & Fixed |
|---|---|---|---|---|---|
| Phase 1 (SRS v2.0) | `49 passed, 1 deselected` | `94%` | Clean | `0` errors (39 files) | Removed Login few-shot bleed (`v3.1` prompt), added cross-module detectors & programmatic boundaries |
| Phase 2 | `52 passed, 1 deselected` (`82.85s`) | `90%` (`4,046` stmts) | Clean | `0` errors (45 files) | Fixed HTTP 302 redirect bypass (`fetch(max_redirects=0)` pre-DNS abort); `str()` cast mypy fix |
| Phase 3 | `62 passed, 1 deselected` (`81.01s`) | `90%` (`4,640` stmts) | Clean | `0` errors (53 files) | Removed duplicate DB model definitions; switched Pillow diff to `tobytes()`; aligned `400 submit_not_allowed` |
| Phase 4 | `72 passed, 1 deselected` (`67.63s`) | `89%` (`5,537` stmts) | Clean | `0` errors (58 files) | Fixed optional `name` on `ApiRequestReviseBody`; mypy narrowing in `api_assertions.py` & `postman_import.py` |
| Phase 5 | `74 passed, 1 deselected` (`62.02s`) | `89%` (`6,017` stmts) | Clean | `0` errors (60 files) | Fixed `CaseRevision.preconditions` → `preconditions_json` |
| **Phase 6 (Final All-Phases Run)** | **`77 passed, 1 deselected` (`66.51s`)** | **`89%` (`6,403` stmts)** | **`All checks passed!`** | **`0` errors (62 files)** | Switched `parse_task_intent()` to word-boundary regex (`7/10` → **`10/10`**); mypy `args` narrowing |

> **Independent AI Quality Gate (`NFR-07`) — Honest Status**: **`FAILED / EXPERIMENTAL`** (unchanged).
> In the Phase 1B live `qwen2.5:1.5b` 30-case benchmark (`eval/phase1b_live_30_results.json`), `7/30` cases were usable (`66.6/100` avg on 23 returned, `1` timeout, `100%` traceability on returned cases, `0` severe privacy/lockout contradictions). `qwen3:4b-instruct-2507-q4_K_M` runs at `1.0–1.74 tok/s` on 4-thread CPU and timed out at `240s` on 2-case generation. Deterministic Phases 2–6 do **not** require Ollama and pass 100% with `AI_PROVIDER=disabled`.

---

## 4. Verbatim Final Verification Logs (All 6 Phases)

### 4.1 Git Log & Database Revision
```text
9b59b22 phase5: SRS v2.0 Bug Reporting & Personal QA Workspace (P5-01..P5-10)
45637ff phase4: SRS v2.0 API Testing Laboratory (P4-01..P4-10)
f59ac8a phase3: SRS v2.0 UI, Text & Input Validation (P3-01..P3-10)
dd4d429 phase2: SRS v2.0 Website Testing Engine (P2-01..P2-10)
7a2cd8f phase1: SRS v2.0 stabilization (P1-01..P1-08)
35a48ad baseline: pre-SRS-v2.0 Foundation + Phase 1 + Phase 1B

alembic current:
09d1f585463f (head)
```

### 4.2 Ruff & mypy
```text
Command: .venv\Scripts\python.exe -m ruff check --fix --ignore E501,UP047 app ui demo tests; .venv\Scripts\python.exe -m mypy app
All checks passed!
Success: no issues found in 62 source files
```

### 4.3 Full Pytest Suite Output (77 Passed, 1 Deselected, 89% Coverage)
```text
Command: .venv\Scripts\python.exe -m pytest -m "not ollama" -v --cov=app --cov-report=term-missing
platform win32 -- Python 3.12.13, pytest-8.4.2, pluggy-1.7.0 -- E:\Test pilot\.venv\Scripts\python.exe
collected 78 items / 1 deselected / 77 selected

tests/integration/test_api_coverage.py::test_settings_modules_envs_builds_and_projects_routes PASSED [  1%]
tests/integration/test_api_coverage.py::test_sources_reqs_cases_bugs_chats_and_exports_routes PASSED [  2%]
tests/integration/test_functional_acceptance_5flows.py::test_five_flow_functional_acceptance PASSED [  3%]
tests/integration/test_phase1_api.py::test_auth_and_health_endpoints PASSED [  5%]
tests/integration/test_phase1_api.py::test_at01_project_isolation_and_lifecycle PASSED [  6%]
tests/integration/test_phase1_api.py::test_at02_and_at03_end_to_end_phase1_flow PASSED [  7%]
tests/integration/test_phase1_api.py::test_recover_interrupted_jobs PASSED [  9%]
tests/integration/test_phase1_api.py::test_alembic_roundtrip_migration PASSED [ 10%]
tests/integration/test_phase2_browser_e2e.py::test_phase2_real_playwright_acceptance_at2_01_to_at2_06 PASSED [ 11%]
tests/integration/test_phase3_ui_e2e.py::test_phase3_routes_return_503_when_capability_disabled PASSED [ 12%]
tests/integration/test_phase3_ui_e2e.py::test_phase3_real_playwright_acceptance_at3_01_to_at3_05 PASSED [ 14%]
tests/integration/test_phase4_api_lab_e2e.py::test_phase4_routes_return_503_when_disabled PASSED [ 15%]
tests/integration/test_phase4_api_lab_e2e.py::test_phase4_api_lab_acceptance_at4_01_to_at4_05 PASSED [ 16%]
tests/integration/test_phase5_workspace.py::test_phase5_routes_return_503_when_disabled PASSED [ 18%]
tests/integration/test_phase5_workspace.py::test_phase5_workspace_acceptance_at5_01_to_at5_05 PASSED [ 19%]
tests/integration/test_phase6_agent_e2e.py::test_phase6_routes_return_503_when_disabled PASSED [ 20%]
tests/integration/test_phase6_agent_e2e.py::test_phase6_intent_benchmark_at6_06 PASSED [ 22%]
tests/integration/test_phase6_agent_e2e.py::test_phase6_supervised_agent_acceptance_at6_01_to_at6_05 PASSED [ 23%]
tests/unit/test_ai_orchestrator.py::test_orchestrator_repairs_once_and_succeeds PASSED [ 24%]
tests/unit/test_ai_orchestrator.py::test_orchestrator_fails_cleanly_after_second_invalid_output PASSED [ 25%]
tests/unit/test_cases_service.py::test_cases_service_validation_revisions_duplicates_and_filters PASSED [ 27%]
tests/unit/test_consistency.py::test_flags_hallucinated_lockout PASSED   [ 28%]
tests/unit/test_consistency.py::test_blocks_privacy_email_disclosure_contradiction PASSED [ 29%]
tests/unit/test_consistency.py::test_blocks_password_boundary_and_token_contradictions PASSED [ 31%]
tests/unit/test_consistency.py::test_flags_promo_contradiction_step_order_and_clean_case PASSED [ 32%]
tests/unit/test_consistency.py::test_strict_generated_case_draft_requires_traceability_or_exploratory PASSED [ 33%]
tests/unit/test_duplicate_benchmark.py::test_duplicate_detector_precision_and_recall PASSED [ 35%]
tests/unit/test_extractors.py::test_extract_utf8_markdown PASSED         [ 36%]
tests/unit/test_extractors.py::test_extract_docx_with_table PASSED       [ 37%]
tests/unit/test_extractors.py::test_reject_unsupported_corrupt_and_oversized PASSED [ 38%]
tests/unit/test_extractors.py::test_reject_scanned_blank_pdf PASSED      [ 40%]
tests/unit/test_jobs_and_worker.py::test_job_queue_idempotency_claim_and_cancel PASSED [ 41%]
tests/unit/test_jobs_and_worker.py::test_worker_execute_job_error_and_cancel_paths PASSED [ 42%]
tests/unit/test_phase2_contracts_and_policy.py::test_action_plan_validation_rejects_unsafe_paths_and_actions PASSED [ 44%]
tests/unit/test_phase2_contracts_and_policy.py::test_policy_adapter_scope_and_approval_checks PASSED [ 45%]
tests/unit/test_phase3_inspections.py::test_text_rules_detect_anomalies_and_preserve_tamil_currency_trademark PASSED [ 46%]
tests/unit/test_phase3_inspections.py::test_text_rules_allowlist_and_ignored_patterns_suppress_candidates PASSED [ 48%]
tests/unit/test_phase3_inspections.py::test_text_rules_handles_invalid_regex_and_blank_entries PASSED [ 49%]
tests/unit/test_phase3_inspections.py::test_layout_rules_detect_overflow_off_viewport_clipped_broken_img_missing_label PASSED [ 50%]
tests/unit/test_phase3_inspections.py::test_layout_rules_clean_page_produces_zero_findings PASSED [ 51%]
tests/unit/test_phase3_inspections.py::test_visual_diff_match_shift_mask_and_incomparable PASSED [ 53%]
tests/unit/test_phase3_inspections.py::test_input_matrix_respects_confirmed_bounds_and_never_invents_limits PASSED [ 54%]
tests/unit/test_phase3_inspections.py::test_field_runner_blocks_allow_submit_by_default PASSED [ 55%]
tests/unit/test_phase4_api_lab.py::test_resolve_json_path_nested_and_missing PASSED [ 57%]
tests/unit/test_phase4_api_lab.py::test_evaluate_assertions_empty_returns_observed_never_pass PASSED [ 58%]
tests/unit/test_phase4_api_lab.py::test_evaluate_assertions_typed_operators_and_bool_int_distinction PASSED [ 59%]
tests/unit/test_phase4_api_lab.py::test_evaluate_assertions_invalid_json_and_unsupported_op PASSED [ 61%]
tests/unit/test_phase4_api_lab.py::test_generate_api_input_variants_respects_contracts_without_inventing_bounds PASSED [ 62%]
tests/unit/test_phase4_api_lab.py::test_postman_import_static_maps_requests_and_flags_scripts_and_auth PASSED [ 63%]
tests/unit/test_phase4_api_lab.py::test_postman_import_rejects_invalid_json PASSED [ 64%]
tests/unit/test_phase4_api_lab.py::test_api_runner_blocks_mutation_missing_secret_and_traversal_before_network PASSED [ 66%]
tests/unit/test_policy_and_security.py::test_redact_text_and_mapping PASSED [ 67%]
tests/unit/test_policy_and_security.py::test_wrap_untrusted_content_escapes_delimiters PASSED [ 68%]
tests/unit/test_policy_and_security.py::test_sanitize_spreadsheet_cell_prefixes_formulas[=cmd|' /C calc'!A0] PASSED [ 70%]
tests/unit/test_policy_and_security.py::test_sanitize_spreadsheet_cell_prefixes_formulas[+1+1] PASSED [ 71%]
tests/unit/test_policy_and_security.py::test_sanitize_spreadsheet_cell_prefixes_formulas[-2+3] PASSED [ 72%]
tests/unit/test_policy_and_security.py::test_sanitize_spreadsheet_cell_prefixes_formulas[@SUM(1+1)] PASSED [ 74%]
tests/unit/test_policy_and_security.py::test_sanitize_spreadsheet_cell_prefixes_formulas[   =HYPERLINK('http://evil')] PASSED [ 75%]
tests/unit/test_policy_and_security.py::test_sanitize_spreadsheet_cell_prefixes_formulas[\t=1+1] PASSED [ 76%]
tests/unit/test_policy_and_security.py::test_sanitize_spreadsheet_cell_preserves_normal_text PASSED [ 77%]
tests/unit/test_policy_and_security.py::test_path_traversal_and_filename_sanitization PASSED [ 79%]
tests/unit/test_policy_and_security.py::test_environment_policy_blocks_production_and_unknown PASSED [ 80%]
tests/unit/test_policy_and_security.py::test_settings_safety_rails PASSED [ 81%]
tests/unit/test_policy_and_security.py::test_canonical_json_sha256_is_stable PASSED [ 83%]
tests/unit/test_provider_and_errors.py::test_ollama_provider_health_and_errors PASSED [ 84%]
tests/unit/test_provider_and_errors.py::test_mock_and_disabled_providers_and_factory PASSED [ 85%]
tests/unit/test_provider_and_errors.py::test_strip_code_fence PASSED     [ 87%]
tests/unit/test_provider_and_errors.py::test_simplify_schema_for_ollama PASSED [ 88%]
tests/unit/test_provider_and_errors.py::test_config_token_and_timezone_validation PASSED [ 89%]
tests/unit/test_provider_and_errors.py::test_time_utils PASSED           [ 90%]
tests/unit/test_provider_and_errors.py::test_storage_lifecycle_and_orphan_cleanup PASSED [ 92%]
tests/unit/test_provider_and_errors.py::test_extractors_edge_cases PASSED [ 93%]
tests/unit/test_srs_v2_phase1.py::test_p1_03_generate_prompt_is_domain_neutral PASSED [ 94%]
tests/unit/test_srs_v2_phase1.py::test_p1_05_programmatic_boundaries_no_invented_limits PASSED [ 96%]
tests/unit/test_srs_v2_phase1.py::test_consistency_flags_cross_module_bleed PASSED [ 97%]
tests/unit/test_srs_v2_phase1.py::test_p1_06_incomplete_batch_reported_explicitly PASSED [ 98%]
tests/unit/test_srs_v2_phase1.py::test_p1_08_capabilities_expose_experimental_status PASSED [100%]

Name                                  Stmts   Miss  Cover   Missing
-------------------------------------------------------------------
app\__init__.py                           1      0   100%
app\ai\__init__.py                        0      0   100%
app\ai\boundaries.py                     37      4    89%   40, 55, 83-84
app\ai\consistency.py                    94      6    94%   33, 49, 146, 224, 236, 249
app\ai\orchestrator.py                   50      2    96%   126-127
app\ai\prompts.py                         7      0   100%
app\ai\provider.py                      164      2    99%   207-208
app\ai\schemas.py                        73      0   100%
app\api\__init__.py                       0      0   100%
app\api\agent_routes.py                  68      1    99%   97
app\api\api_lab_routes.py               116     12    90%   110-112, 138-140, 169, 303-307, 329-330
app\api\auth.py                          13      0   100%
app\api\browser_routes.py               157     32    80%   45, 120-132, 220-245, 287-297, 373-419, 429-441, 471, 543, 546-547
app\api\inspections_routes.py           102      2    98%   137-138
app\api\reporting_routes.py             115      2    98%   190-191
app\api\routes.py                       325      9    97%   125, 758-770, 812, 929, 1343-1344, 1380-1381
app\api\schemas.py                      187      0   100%
app\config.py                           144      5    97%   21, 144-145, 195-196
app\db\__init__.py                        0      0   100%
app\db\base.py                            3      0   100%
app\db\models.py                        670      0   100%
app\db\repositories.py                   31      1    97%   38
app\db\session.py                        53      4    92%   52, 60, 82-83
app\domain\__init__.py                    0      0   100%
app\domain\enums.py                     140      0   100%
app\domain\time_utils.py                 20      0   100%
app\evidence\__init__.py                  0      0   100%
app\evidence\extractors.py              103     12    88%   68-69, 100, 110, 128-133, 157, 175-178
app\evidence\storage.py                  47      6    87%   34-37, 64-65
app\inspections\__init__.py               0      0   100%
app\inspections\api_assertions.py       165     26    84%   48, 52, 63, 67, 73, 80-84, 190-195, 198-204, 244, 266, 286-287, 341, 385-387, 411-413
app\inspections\input_cases.py           51      2    96%   81-82
app\inspections\text_rules.py            73      2    97%   61, 66
app\inspections\ui_rules.py              39      0   100%
app\inspections\visual_diff.py           45      0   100%
app\jobs\__init__.py                      0      0   100%
app\jobs\queue.py                        66      2    97%   92, 110
app\jobs\worker.py                       86     37    57%   82-86, 94-103, 107-135, 139-140
app\main.py                              71      9    87%   43-45, 87-91, 105-110
app\policy\__init__.py                    0      0   100%
app\policy\redaction.py                  36      1    97%   59
app\policy\scope.py                      34      2    94%   33-34
app\runners\__init__.py                  12      0   100%
app\runners\api.py                      121     16    87%   66, 74-77, 102, 141-143, 153, 171-179
app\runners\browser.py                  203    120    41%   36-37, 43-47, 62, 97-105, 110-133, 151, 157-172, 174-187, 209, 221, 240-243, 269, 282-300, 324-386, 420-496, 504, 508-509
app\runners\browser_inspect.py           11      0   100%
app\runners\contracts.py                126     27    79%   72, 74-75, 78, 80, 82, 84, 132-136, 161-164, 166, 168, 170, 173-185, 201
app\runners\policy_adapter.py            53      3    94%   17, 25, 42
app\runners\postman_import.py           149     26    83%   56-58, 61-62, 79, 95-96, 98, 123, 127-128, 137, 141, 143-144, 153, 172-173, 176-181, 201, 217, 220
app\runners\ui_runner.py                 62     39    37%   117, 126-160, 178, 185-235
app\services\__init__.py                  0      0   100%
app\services\agent_service.py           283     45    84%   141, 146, 157, 179, 210, 220, 225-227, 244, 255, 274, 284, 344, 373, 420, 452, 458, 467, 490-491, 498, 517-537, 540, 580-588, 590-593, 608, 612-623, 644-645
app\services\ai_tasks.py                173     21    88%   65-71, 77, 106, 131, 142, 144, 152, 197-198, 202-205, 212, 235-236, 276, 343, 420
app\services\api_lab_service.py         256     43    83%   53, 84, 87, 106, 109, 158-169, 173-174, 196-197, 332, 375, 380, 424-457, 474, 477, 531, 539, 547, 552, 686, 693, 703, 735-783, 868-869
app\services\browser_service.py         195     29    85%   67, 77, 177, 339-367, 384, 387, 400, 445, 575, 599, 602
app\services\bugs.py                    144     22    85%   61, 113, 115, 205, 209-210, 212, 214, 216, 218, 220, 222, 224, 226, 230, 234, 236, 238, 268, 274-275, 330
app\services\cases.py                   260      7    97%   70, 89, 121, 418, 459, 512, 569
app\services\exports.py                 113      7    94%   133-134, 136, 218, 222, 281, 283
app\services\inspections_service.py     199     21    89%   55, 204, 219-220, 376, 379-380, 384-386, 389, 417-418, 444, 449-450, 456-458, 608-609
app\services\projects.py                175     12    93%   37, 65, 115, 118, 120, 122, 214, 274, 276, 280, 304, 353
app\services\reporting_service.py       362     49    86%   101, 103, 105, 107, 109-110, 174, 177, 181, 256, 284, 326, 344, 383, 386, 422, 502, 512, 540-543, 549-564, 600, 707, 726-729, 745, 753, 758, 765, 767, 777, 788-819, 823
app\services\sources_reqs.py            120     12    90%   35, 37, 176, 178, 254-255, 257-260, 262, 358
-------------------------------------------------------------------
TOTAL                                  6403    680    89%
=========== 77 passed, 1 deselected, 1 warning in 66.51s (0:01:06) ============
```

> *Note on `app/runners/browser.py` (`41%`) and `app/runners/ui_runner.py` (`37%`)*: Playwright executes callbacks inside greenlets/driver threads that default coverage tracing does not count. All real Chromium end-to-end checks (`AT2-01`–`AT2-06`, `AT3-01`–`AT3-05`, `AT6-02`) executed and passed against the live local fixture.

---

## 5. How to Enable All 6 Phases Locally

Add these flags to `.env` (copy from `.env.example` if needed) and restart with `.\scripts\start.ps1`:

```env
AI_PROVIDER=disabled          # or 'ollama' with qwen2.5:1.5b for experimental drafts
ENABLE_BROWSER=true           # Phase 2: Website Inspector, Workflows, Findings
ENABLE_UI_CHECKS=true         # Phase 3: UI/Text/Responsive/Visual/Input Matrix
ENABLE_API_LAB=true           # Phase 4: API Testing Laboratory
ENABLE_REPORTING=true         # Phase 5: Unified Findings, Metrics, Reports, Backups
ENABLE_AGENT=true             # Phase 6: Supervised Testing Agent
```

Start the synthetic demo site in a separate terminal for safe offline practice:
```powershell
.venv\Scripts\python.exe -m uvicorn demo.sample_qa_site.app:app --host 127.0.0.1 --port 9001
```
