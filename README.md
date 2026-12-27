# TestPilot AI (Foundation + Phase 1)

Local-first, single-user AI software testing assistant built incrementally from **TestPilot AI SRS v1.0**.

## What Is Included (Foundation + Phase 1)
- **Complete multi-phase-compatible SQLite schema & Alembic migration** (`WAL`, `foreign_keys=ON`, `busy_timeout=10000`) covering Phases 1–4 entities.
- **Loopback FastAPI service (`127.0.0.1:8000`)** with per-install bearer token authentication, optimistic concurrency (`expected_version` / HTTP `409`), project isolation (`404` on cross-project IDs), request IDs, and safe error envelopes.
- **Durable SQLite background job queue & single-worker processor** (`python -m app.jobs.worker`) with idempotency keys, lease heartbeat, cancellation, and startup crash recovery.
- **Local Ollama adapter** (`qwen3:4b-instruct-2507-q4_K_M` default) using loopback `/api/chat` with Ollama-compatible simplified JSON Schema (stripping unsupported `minLength`/`maxLength`/`title`/`default`/`minItems`/`maxItems`/`pattern`/`examples`), full strict Pydantic v2 validation, one bounded repair retry, prompt-injection delimiters, secret redaction, and explicit `mock` / `disabled` modes.
- **Document extraction & safety**: UTF-8 `.txt`/`.md`, text `.pdf`, and `.docx` with magic-byte checks, size caps, DOCX zip-bomb guard, and actionable errors for encrypted, corrupt, or scanned-only PDFs.
- **Manual QA workflows (`FR-101`–`FR-110`)**: Projects, modules, environments (production/unknown blocked), builds, sources, AI analysis, versioned requirements, test case draft generation & review queue (with duplicate warnings and immutable revisions), bug drafting (keeps missing actual behavior as `Unknown`, independent severity/priority + rationale), read-only Testing Mentor chat, UTF-8 BOM CSV & multi-sheet XLSX export (`Cases`, `Steps`, `Bugs`) with formula-injection protection, dashboard metrics, and health diagnostics.
- **Streamlit multipage UI (`127.0.0.1:8501`)** with project-local `.streamlit/config.toml` (`gatherUsageStats = false`, `headless = true`, `address = "127.0.0.1"`), talking strictly to the loopback API and prominently warning whenever `AI_PROVIDER=mock` is active.
- **Phase 2–4 boundaries**: Runs, Automation, Android, and Vision remain gated behind capability flags and return `503 capability_unavailable`.

## Verified Quick Start (Windows PowerShell)

```powershell
# 1. Setup venv, dependencies, .env, DB migration, and optional model check
.\scripts\setup.ps1

# 2. Ensure Ollama is running locally with the default model (if using live AI)
ollama list
# ollama pull qwen3:4b-instruct-2507-q4_K_M

# 3. Launch API (8000), worker, and Streamlit UI (8501)
.\scripts\start.ps1
```

Endpoints:
- UI: `http://127.0.0.1:8501`
- API OpenAPI docs: `http://127.0.0.1:8000/docs`
- Stop all processes: `.\scripts\stop.ps1`
- Online SQLite backup: `.\scripts\backup.ps1`

## Development & Verification Commands

```powershell
# Full non-Ollama test suite with coverage
.venv\Scripts\python.exe -m pytest -m "not ollama" --cov=app --cov-report=term-missing

# Optional live Ollama smoke test (requires local Ollama + qwen3:4b-instruct-2507-q4_K_M)
.venv\Scripts\python.exe -m pytest -m ollama -v

# Lint & type check
.venv\Scripts\python.exe -m ruff check --ignore E501,UP047 app ui tests
.venv\Scripts\python.exe -m mypy app
```

## Phase 2 — Website Testing Engine (`ENABLE_BROWSER=true`)
- **Playwright Chromium** installed into `.venv` (`playwright==1.66.1`, Chromium `161.0.8219.4` v1260).
- **Synthetic localhost fixture**: `.venv\Scripts\python.exe -m uvicorn demo.sample_qa_site.app:app --host 127.0.0.1 --port 9001` (supports `?mode=clean|flawed`).
- **UI pages**: `Website Inspector`, `Workflows`, `Findings` (set `ENABLE_BROWSER=true` in `.env` and restart API).
- **Forward migration**: `e48de3e61c1b` (`browser_sessions`, `workflows`, `workflow_revisions`, `workflow_approvals`, `workflow_runs`, `workflow_run_steps`, `observations`, `findings`).
- **Acceptance report**: [docs/phase_acceptance/phase2_v2_report.md](docs/phase_acceptance/phase2_v2_report.md).

## Phase 3 — UI, Text & Input Validation (`ENABLE_UI_CHECKS=true`)
- **Deterministic modules (`app/inspections/`)**: `text_rules.py` (anomalies preserving Tamil/Unicode/currency/trademarks), `ui_rules.py` (overflow/off-viewport/clipped/broken-image/missing-label across `1440×900`, `768×1024`, `390×844`), `visual_diff.py` (Pillow diff, dynamic masks, tolerance, incomparable guard), `input_cases.py` (benign non-submitting field matrix).
- **UI pages**: `UI & Text Checks` (`ui/pages/11_UI_Text_Checks.py`) and `Input Validation` (`ui/pages/12_Input_Validation.py`).
- **Forward migration**: `5a29894e88fe` (`visual_baselines`, `finding_rule_exceptions`, `findings.fingerprint`).
- **Acceptance report**: [docs/phase_acceptance/phase3_v2_report.md](docs/phase_acceptance/phase3_v2_report.md).

## Phase 4 — API Testing Laboratory (`ENABLE_API_LAB=true`)
- **Core modules**: `app/inspections/api_assertions.py` (typed JSON/status/header/duration assertions & contract variants), `app/runners/postman_import.py` (static Postman v2.1 importer, no scripts/network), `app/runners/api.py` (bounded HTTPX runner, pre-redirect scope guard, runtime-only secrets, redaction).
- **UI page**: `API Lab` (`ui/pages/13_API_Lab.py`).
- **Forward migration**: `21ea7b1ec75c` (`api_collections`, `api_requests`, `api_request_revisions`, `api_approvals`, `api_runs`, `api_run_results`).
- **Acceptance report**: [docs/phase_acceptance/phase4_v2_report.md](docs/phase_acceptance/phase4_v2_report.md).

## Phase 5 — Bug Reporting & Personal QA Workspace (`ENABLE_REPORTING=true`)
- **Core modules**: `app/services/reporting_service.py` (unified Findings inbox, deterministic Finding→Draft Bug, polarity-aware duplicate suggestions, suites & immutable-snapshot runs with retry, deterministic metrics/coverage separating findings from asserted failures, timezone-accurate Markdown/CSV reports, online SQLite backup & staged SHA-256/`PRAGMA integrity_check` verification) and `app/api/reporting_routes.py`.
- **UI page**: `Reports & Workspace` (`ui/pages/14_Reports_and_Workspace.py`).
- **Migration**: None required (reused existing Phase 1–4 schema).
- **Acceptance report**: [docs/phase_acceptance/phase5_v2_report.md](docs/phase_acceptance/phase5_v2_report.md).

## Phase 6 — Supervised Intelligent Testing Agent (`ENABLE_AGENT=true`)
- **Core modules**: `app/services/agent_service.py` (word-boundary deterministic intent parser, allowlisted finite tools max 10 steps, canonical SHA-256 single-use plan approvals, bounded sequential orchestration, cancel support, advisory regression recommendations, append-only audit trail) and `app/api/agent_routes.py`.
- **UI page**: `Agent Workspace` (`ui/pages/15_Agent_Workspace.py`).
- **Forward migration**: `09d1f585463f` (`agent_tasks`, `agent_audit_events`).
- **Acceptance report**: [docs/phase_acceptance/phase6_v2_report.md](docs/phase_acceptance/phase6_v2_report.md).
- **Complete 6-phase summary & verbatim test logs**: [docs/ALL_PHASES_SUMMARY_AND_TEST_LOGS.md](docs/ALL_PHASES_SUMMARY_AND_TEST_LOGS.md).

## Phase 1B Quality Stabilization Highlights
- **Strict grounded schema (`app/ai/schemas.py`)**: `type`, `priority`, `requirement_refs`, `assumptions`, `unanswered_questions`, `test_objective`, `test_technique`, `input_data`, `preconditions`, and `confirmed_facts` are all explicitly required with zero silent defaults. Non-exploratory cases require `>=1` valid project-scoped requirement reference; exploratory cases must explicitly set `is_exploratory=true`.
- **Contradiction & consistency checker (`app/ai/consistency.py`)**: Post-generation stage flags `BLOCKED` or `NEEDS_REQUIREMENT_CLARIFICATION` for lockout hallucinations, email-existence privacy disclosures, password/token/promo contradictions, wrong step ordering, and invented redirects/spec gaps (never auto-discarding drafts).
- **Polarity- & boundary-aware duplicate detection (`app/services/cases.py`)**: Achieved **`100.0%` precision and `100.0%` recall** (`TP=5, FP=0, TN=6, FN=0`) on the labeled benchmark (`tests/unit/test_duplicate_benchmark.py`).
- **Evaluation artifacts**: [eval/phase1b_dataset.json](eval/phase1b_dataset.json), [eval/phase1b_live_30_results.json](eval/phase1b_live_30_results.json), [eval/phase1b_evaluation_summary.json](eval/phase1b_evaluation_summary.json).
- **Current Phase 1B verdict**: **FAIL on NFR-07 live batch quality** (`7/30` usable, `66.6/100` avg on returned `23` cases, `1` timeout, `7/23` cross-module bleed from the concrete Login few-shot example in `v3.0` on `qwen2.5:1.5b`). Traceability reached **`100%` (`23/23`)** and severe privacy/lockout contradictions dropped from **`3` → `0`**. Phase 2 remains **on hold** pending approval.

## Measured Performance & Model Benchmark (Verified Locally — CPU-Only, 4 Threads)

| Model | Role | Runtime RAM (`num_ctx=2048`) | Cold Load | Eval Speed | Valid JSON | Pydantic 1st-Try (post-fix) | Cold 2-Case / Warm Bug |
|---|---|---|---|---|---|---|---|
| **`qwen2.5:1.5b`** (Apache-2.0, 986 MB) | Recommended low-RAM draft/mentor model | **`0.97 GiB`** | `5.99 s` | **`6.4–14.9 tok/s`** | **`100%`** | **`100%`** (12/12 calls incl. 30-case eval) | `62–103 s` / `24–77 s` |
| **`llama3.2:1b`** (Llama 3.2 License, 1.3 GB) | Fast brief-draft alternative | `1.29 GiB` | `7.45 s` | `6.2–13.0 tok/s` | `100%` (post-fix) | **`100%`** (2/2 post-fix) | `57.6 s` / `44.6 s` |
| **`qwen3:4b-instruct-2507-q4_K_M`** (Apache-2.0, 2.5 GB) | Heavyweight quality candidate (slow on CPU) | `2.97 GiB` (`3.26 GiB` @ 4096) | `5.48 s` | `1.0–1.7 tok/s` | `100%` (warm) | Timed out on 2-case gen | `>240 s` timeout / `187.5 s` |
| **`deepseek-coder:latest`** (776 MB) | Retained for Phase 3 automation-code candidate | — | — | — | — | Not used for manual QA prose | — |

### Tuning Defaults in `.env.example`
- `AI_CONTEXT_TOKENS=2048` (saves ~290 MB RAM vs `4096`)
- `AI_MAX_OUTPUT_TOKENS=768` (prevents runaway CPU generation)
- `AI_KEEP_ALIVE=5m` (avoids cold reloads across sequential jobs)
- `AI_CASE_BATCH=3` (realistic batch size on CPU-only laptops)
- `AI_MENTOR_MODEL=` (optional smaller model routing for `mentor_answer` and `draft_bug`)
- `OLLAMA_MODEL=qwen3:4b-instruct-2507-q4_K_M` (set `OLLAMA_MODEL=qwen2.5:1.5b` for responsive CPU-only usage on 8 GB / 4-thread laptops; see live 30-case quality caveat below)

### Application Overhead
- DB migrate + init (fresh SQLite): `1.69 s` (`3bb1f99e3a66`); disk free: `29.27 GB`.
- FastAPI startup / `/api/v1/health` latency: `14.22 s` / `547.0 ms`.
- Streamlit startup / home HTTP latency: `6.77 s` / `62.0 ms` (HTTP `200`, `2,943` bytes).

## Known Limitations & Troubleshooting
1. **CPU-only speed vs. small-model quality trade-off**:
   - `qwen3:4b-instruct-2507-q4_K_M` is too slow on 4-thread CPU (`1.0–1.7 tok/s`, timed out at `240 s` for 2 cases).
   - `qwen2.5:1.5b` is fast and 100% schema-valid (`0` retries across `10/10` 3-case batches), **but** in a strict 30-case live evaluation scored **`68.3/100` average (`15/30` = `50%` usable with minor/no edits)** — below SRS NFR-07's `>= 80%` pilot target. Human review is mandatory before approving any AI draft.
2. **Optional schema fields omitted by 1.5B models**: Because `type`, `priority`, `requirement_refs`, `assumptions`, and `unanswered_questions` had Pydantic defaults in `GeneratedCaseDraft`, `qwen2.5:1.5b` defaulted all 30 cases to `type="positive"`, `priority="P2"`, empty `assumptions`/`unanswered_questions`, and omitted `requirement_refs` on `27/30` cases. Next polish step: make those fields required in the schema.
3. **Polarity-blind duplicate hint**: `SequenceMatcher` at `0.72` flagged opposite-polarity pairs (`"Valid Email"` vs `"Invalid Email"` = `0.97`, `"Short Password"` vs `"Long Password"` = `0.79`) as duplicate candidates. Review warnings manually before discarding.
4. **Ollama `0.20.4` JSON Schema grammar error (FIXED)**: Passing full Pydantic v2 `model_json_schema()` caused HTTP `500` (`"failed to load model vocabulary required for format"`). Fixed via `_simplify_schema_for_ollama()` in `app/ai/provider.py`, preserving real model fields named `"title"` inside `properties`.
5. **Streamlit onboarding prompt**: `.streamlit/config.toml` sets `gatherUsageStats = false` and `headless = true`. If prompted for `Email:` on a fresh profile, press Enter once or create `%USERPROFILE%\.streamlit\credentials.toml` with `[general]\nemail = ""`.
6. **Host RAM/CPU & launcher RSS**: `systeminfo`/CIM was blocked inside the sandbox; `uv` launcher stubs report `4.5–5.0 MB` instead of the child `cpython-3.12` RSS.
7. **Mock mode separation**: `AI_PROVIDER=mock` is strictly for automated testing and offline demos; UI prominently warns `MOCK MODE`.
8. **Offline / Manual Mode**: Manual QA workflows and CSV/XLSX exports work with zero AI latency when Ollama is stopped.

## Compatibility Notes
- **Python**: CPython `3.12.13` (installed via `uv`).
- **Windows timezones**: `tzdata` installed for `zoneinfo.ZoneInfo("Asia/Kolkata")`.
- **Alembic config**: Added `path_separator = os` in `alembic.ini` to eliminate Alembic deprecation warnings.
- See [docs/architecture.md](docs/architecture.md) for architecture boundaries and Phase 1 traceability.
