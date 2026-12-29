# TestPilot AI (`v1.0.0`)

Local-first, single-user AI-assisted website & API QA workstation (**SRS v2.0, Phases 1–6**).

All hard safety and security rails are enabled by default:
- Loopback-only binding (`127.0.0.1`), per-install bearer token auth, cross-project `404` isolation.
- Non-overridable `ENABLE_TELEMETRY=false`, `ALLOW_PRODUCTION=false`, and `EMERGENCY_CLEANUP_ENABLED=true`.
- Pre-DNS redirect aborts in Playwright (`route.fetch(max_redirects=0)`) and `follow_redirects=False` scope checks in HTTPX.
- Single-use SHA-256 hash-bound approvals consumed atomically before external actions.
- In-memory secret substitution, redaction across logs/DB/exports, compositor-level screenshot masking (`SCREENSHOT_MASK_SENSITIVE=true`), and formula-injection escaping (`'=`, `'+`, `'-`, `'@`) on CSV/XLSX exports.
- 100% offline deterministic operation when `AI_PROVIDER=disabled` (default).

---

## What's New in `v1.1.0`
- **In-Memory Staging Auth State (`app/runners/auth_state_store.py`):** Save Playwright `storage_state()` strictly in RAM keyed by `(project_id, environment_id)` with configurable TTL (`AUTH_STATE_TTL_SECONDS=14400`), metadata-only APIs (`POST .../auth-state/save`, `GET/DELETE .../environments/{env_id}/auth-state`), opt-in `reuse_auth_state: bool = False` across sessions/captures/workflows/UI scans/field matrices, non-prod enforcement, and automatic wipe on clear/shutdown/emergency memory cleanup. Zero cookies/tokens ever touch SQLite, disk, logs, or exports.
- **OpenAPI 3.x / Swagger 2.0 & Postman One-Click Sync (`app/runners/openapi_import.py`):** Static JSON parser (no scripts, no external `$ref` fetches, path-traversal guard, runtime-only `secret_ref` mapping), idempotent re-sync matching `(method, normalized_path)` while preserving user-authored assertions and custom headers (`added / updated / unchanged / warnings`), and scope-guarded remote spec fetch (`follow_redirects=False`, 2 MB cap) in API Lab.

## Evaluation Summary Table

Deterministic QA checks are strictly separated from experimental live LLM results:

| Evaluation Suite | Scope / Target | Status | Result |
|---|---|---|---|
| **Offline Regression Suite** (`pytest -m "not ollama"`) | Unit, API, DB migration, security, Playwright & HTTPX E2E | **PASS** | **`93 passed, 0 failed, 1 deselected`**, **`90%` coverage** (`7,170` stmts) |
| **Lint & Static Types** | `ruff check app ui demo tests` & `mypy app` | **PASS** | `All checks passed!`, **`0` mypy errors** (`75` source files) |
| **Corrected Frozen Benchmark** ([eval](eval/pilot_hardening_corrected_results.json)) | 34 synthetic scenarios (extra/missing chars, text, UI clip/align, API) | **PASS** | **`26 TP, 0 FP, 0 FN, 8 TN`** (`100.0%` P / `100.0%` R / `100.0%` F1); 7/7 unique selectors |
| **Blind Holdout Benchmark** (`eval/blind_holdout_results.json`) | 54 previously unseen scenarios | **PASS** | `33 TP, 1 FP, 4 FN, 16 TN` (`97.1%` P / `89.2%` R / `93.0%` F1) |
| **30-Min Persistent-Browser Soak** ([eval](eval/soak_30m_live_results.json)) | 172 cycles, `AI_PROVIDER=disabled`, 7.65 GB Windows host | **PASS** | Chromium peak `213.4 MB` → `0.0 MB` (`0` procs) on close; Python RSS slope `-0.577 MB/cycle` |
| **Disposable DB Migration Roundtrip** | `head (ae347fb4fadc)` → `09d1f585463f` → `head` | **PASS** | Data preserved, `PRAGMA integrity_check = ok`, `foreign_key_check = []` |
| **Live LLM Generation (`NFR-07`)** ([eval](eval/phase1b_evaluation_summary.json)) | `qwen2.5:1.5b` live 30-case evaluation (target ≥ 80% usable) | **FAILED / EXPERIMENTAL** | **`7/30` usable** (`66.6/100` avg on returned `23`), `100%` traceability, `0` severe contradictions. Opt-in only; `AI_PROVIDER=disabled` default |

---

## Quick Start

### Windows (PowerShell)
```powershell
# 1. Setup venv, dependencies, .env, DB migration
.\scripts\setup.ps1

# 2. Launch API (127.0.0.1:8000), worker, and Streamlit UI (127.0.0.1:8501)
.\scripts\start.ps1

# Optional: stop all processes / online SQLite backup
.\scripts\stop.ps1
.\scripts\backup.ps1
```

### Linux / macOS (Bash)
```bash
chmod +x scripts/setup.sh scripts/start.sh
./scripts/setup.sh
./scripts/start.sh
```

### Run in GitHub Codespaces (Free Cloud, Zero Local RAM)
1. Click **Code → Codespaces → Create codespace on `main`** (uses the 2-core / 8 GB RAM devcontainer configured in `.devcontainer/devcontainer.json` with `AI_PROVIDER=disabled`, `MEMORY_PROFILE=standard`, Playwright Chromium, and Alembic migrations pre-installed).
2. In the Codespaces terminal, start TestPilot AI:
   ```bash
   ./scripts/start.sh
   ```
   *(Optional)* In a second terminal, start the local synthetic demo AUT on port `9001`:
   ```bash
   .venv/bin/uvicorn demo.sample_qa_site.app:app --host 127.0.0.1 --port 9001
   ```
3. Open the forwarded **port `8501`** link from the **Ports** tab (confirm all forwarded ports `8501`, `8000`, and `9001` remain **`Private`** — never expose them publicly).
4. **Stop your Codespace when finished** (Actions/Codespaces menu → **Stop Codespace**) to conserve your `60 hrs/month` free tier quota.

### Docker Compose (Loopback-only `127.0.0.1` ports)
```bash
# Start API (8000) + UI (8501) with AI_PROVIDER=disabled
docker compose up --build

# Optionally include the local synthetic demo AUT on http://127.0.0.1:9001
docker compose --profile demo up --build
```

### Synthetic Demo Site (Localhost Fixture)
```powershell
.venv\Scripts\python.exe -m uvicorn demo.sample_qa_site.app:app --host 127.0.0.1 --port 9001
```
Supports `?mode=clean|flawed`.

### Optional Local Ollama (Experimental)
TestPilot AI stays strictly local-first with no cloud AI egress. To opt into experimental local drafting on CPU/8 GB laptops:
```ini
AI_PROVIDER=ollama
OLLAMA_MODEL=qwen2.5:1.5b
MEMORY_PROFILE=low_memory
AI_CONTEXT_TOKENS=1536
AI_CASE_BATCH=1
```
Always review every AI draft before approval. On CPU-only laptops, `qwen3:4b-instruct-2507-q4_K_M` frequently times out.

---

## Architecture & Module Layout (v1.0.0)
- `app/db/models/` — domain-split SQLAlchemy ORM package (`core.py`, `qa.py`, `ai_jobs.py`, `browser.py`, `api_agent.py`) re-exported via `__init__.py`.
- `app/api/routes/` — domain-split FastAPI `/api/v1` router package (`common.py`, `system.py`, `projects.py`, `qa.py`, `ai_jobs.py`) plus `browser_routes.py`, `inspections_routes.py`, `api_lab_routes.py`, `reporting_routes.py`, `agent_routes.py`.
- `app/runners/` — Playwright browser engine, persistent session manager, `screenshot_privacy.py`, `ui_runner.py`, HTTPX API runner, static Postman importer, typed contracts.
- `app/inspections/` — deterministic text, UI layout/clipping/alignment, visual diff, input validation matrix, and API assertion rules.
- `app/policy/` — scope enforcement, secret redaction, configurable low-memory profiles (`standard`, `low_memory`, `ultra_low`, `custom`) with unconditional emergency browser cleanup.
- `ui/` — grouped Streamlit multipage sidebar (`Setup & Design`, `Execution & Inspection`, `API & Reporting`, `Supervised Agent & System`) preserving all 15 pages + Dashboard.

---

## Verification Commands
```powershell
.venv\Scripts\python.exe -m ruff check app ui demo tests
.venv\Scripts\python.exe -m mypy app
.venv\Scripts\python.exe -m pytest -m "not ollama" -v --cov=app --cov-report=term-missing
```

---

## Documentation
- [Daily Tester Guide](docs/DAILY_TESTER_GUIDE.md)
- [Limitations & Troubleshooting](docs/LIMITATIONS_AND_TROUBLESHOOTING.md)
- [All Phases Summary & Verbatim Test Logs](docs/ALL_PHASES_SUMMARY_AND_TEST_LOGS.md)
- [Windows Install Guide](docs/WINDOWS_INSTALL_GUIDE.md)
- [First Pilot Checklist](docs/FIRST_PILOT_CHECKLIST.md)
- [Manual vs Assisted Comparison Template](docs/MANUAL_VS_ASSISTED_COMPARISON_TEMPLATE.md)
- [Architecture Overview](docs/architecture.md)
- [Final Pilot Acceptance Correction Report](docs/phase_acceptance/final_pilot_acceptance_correction_report.md)
