# TestPilot AI — SRS v2.0 Phase 1 Acceptance Report

**Phase**: Phase 1 — AI / Manual QA Stabilization (bounded, existing code)
**Date**: 27 December 2026
**Baseline commit**: `35a48ad` (`baseline: pre-SRS-v2.0 Foundation + Phase 1 + Phase 1B`)
**Pre-change backup**: `data/backups/testpilot_backup_20261227_125700.db` (`PRAGMA integrity_check == 'ok'`)
**Phase 2 status**: **Not started** (awaiting product owner review & approval)

## 1. Requirements Status (`P1-01` – `P1-08`)

| ID | Requirement | Status | Evidence |
|---|---|---|---|
| `P1-01` | Inspect repo, back up DB, baseline commit, disposable migration test | **PASS** | Commit `35a48ad`, verified backup above, `test_alembic_roundtrip_migration` uses `tmp_path` (never downgrades `data/testpilot.db`) |
| `P1-02` | Manual project/req/case/bug CRUD, CSV/XLSX, offline operation | **PASS** | `test_at01`, `test_at02_and_at03`, `test_five_flow_functional_acceptance`, `test_sources_reqs_cases_bugs_chats_and_exports_routes` |
| `P1-03` | Domain-neutral global prompt (zero Login/business anchors) | **PASS** | `app/ai/prompts.py` (`v3.1`), `test_p1_03_generate_prompt_is_domain_neutral` |
| `P1-04` | Strict schema, traceability, exploratory label, provenance | **PASS** | `app/ai/schemas.py`, `app/services/ai_tasks.py`, `test_strict_generated_case_draft_requires_traceability_or_exploratory` |
| `P1-05` | Programmatic numeric boundaries (no invented limits) & contradiction check | **PASS** | `app/ai/boundaries.py` (`max=100` -> `99/100/101`, `None` -> `[]`), `app/ai/consistency.py` incl. cross-module bleed flags |
| `P1-06` | Small batch default (2), explicit requested/returned/failed counts | **PASS** | `ai_case_batch=2` in `app/config.py`/`.env.example`/`3_Test_Design.py`, `test_p1_06_incomplete_batch_reported_explicitly` |
| `P1-07` | Polarity/boundary-aware duplicate check (warning-only) | **PASS** | `tests/unit/test_duplicate_benchmark.py` (`TP=5, FP=0, TN=6, FN=0`, `100%` P / `100%` R) |
| `P1-08` | Model capability, experimental draft warning, prompt version, live/mock badges | **PASS** | `capabilities()` in `app/config.py`, banners in `ui/api_client.py`, `ui/pages/3_Test_Design.py`, `ui/pages/7_Settings_Health.py`, `test_p1_08_capabilities_expose_experimental_status` |

## 2. Independent AI Quality Gate (`NFR-07`)
- **Status**: **FAILED / EXPERIMENTAL** (retained honestly from Phase 1B Run 1: `7/30` usable, `66.6/100` avg across `23` returned cases, `1` timeout, `7/23` cross-module bleed prior to `v3.1` prompt fix).
- Per SRS v2.0 Section 3.3, AI test-case generation stays visibly labeled **EXPERIMENTAL** in the UI and `/api/v1/health` capabilities and **does not block** Phase 2 deterministic browser engine development.

## 3. v1.0 → v2.0 Conflict & Scope Notes
- Python `3.12.13` retained (no downgrade to `3.11`).
- Prior `data/testpilot.db` preserved untouched (no downgrade); disposable `tmp_path` DB used for migration round-trip test.
- New SRS v2.0 feature flags (`ENABLE_BROWSER`, `ENABLE_UI_CHECKS`, `ENABLE_API_LAB`, `ENABLE_REPORTING`, `ENABLE_AGENT`) added and default to `false` until their respective phases are implemented and verified.
- Hard safety rails retained: `ENABLE_TELEMETRY=false`, `ALLOW_PRODUCTION=false`, loopback binding only, bearer token auth, project isolation.

## 4. Next Recommended Phase
**Phase 2 — Website Testing Engine** (`P2-01`–`P2-10`): install/verify Playwright Chromium (with user consent), build localhost synthetic QA fixture (`demo/sample_qa_site/`), dedicated isolated browser session manager, read-only DOM inventory, screenshot + console/network error capture, typed workflow replay with explicit approval, and initial Findings review queue.
