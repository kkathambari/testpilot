# TestPilot AI (`v1.2.0`)

**Local-first, human-supervised website & API QA workstation** engineered for Windows 8 GB RAM / CPU-only laptops (with Linux/macOS, Docker, and GitHub Codespaces support).

TestPilot AI combines **deterministic browser, UI, accessibility, text, input, visual, and API testing** with optional **local Ollama AI assistance** (`AI_PROVIDER=disabled` by default). Deterministic tools collect evidence and run explicit assertions; the human tester always reviews and approves target scopes, workflow mutations, visual baselines, and confirmed defects.

> **Status & honesty notice:** This repository is a **single-user personal QA workstation**, not a multi-tenant SaaS product and not validated for unrestricted production/enterprise use. Live small-model LLM test generation (`qwen2.5:1.5b`) remains **`FAILED / EXPERIMENTAL`** (`NFR-07`).

---

## Architecture

```mermaid
flowchart TD
    U[Human QA Tester] --> UI[Streamlit UI — 15 pages + Dashboard]
    UI -->|Bearer Auth, 127.0.0.1| API[FastAPI Service /api/v1]
    API --> DB[(SQLite WAL + FKs + Alembic)]
    API --> Q[Durable Job Queue & Worker]
    API --> POL[Policy: SSRF + 4-Mode Network Guard + Single-Use SHA-256 Approvals]
    POL --> BW[Playwright Chromium Runner & Read-Only Crawler]
    POL --> HX[HTTPX Streaming API Runner]
    BW --> RED[Central Redaction & Compositor Screenshot Masking]
    HX --> RED
    RED --> OBS[Observations, Findings & Reports]
    OBS --> DB
    API -.->|Optional, disabled default| AI[Local Ollama AI / Classical Deterministic Test Design]
    AI --> DRF[Reviewable Drafts — Never Auto-Approved]
    DRF --> U
```

---

## Key Capabilities
- **4-Mode Browser Network Policy (`app/policy/network_policy.py`):** Separates `readonly_discovery`, `readonly_inspection`, `approved_execution`, and `authorized_mutation`. Read-only crawling blocks `POST`/`PUT`/`PATCH`/`DELETE`, GraphQL mutations, WebSockets, `sendBeacon`/ping, and form submits at both DOM and Playwright route layers (fail-closed).
- **SSRF & Redirect Protection (`app/policy/ssrf.py`):** Blocks cloud metadata endpoints, alternate IP encodings (hex/octal/decimal/short/IPv4-mapped IPv6), embedded URL credentials, encoded hosts, path traversal, and unapproved loopback/private networks; Playwright aborts 3xx redirects pre-DNS (`route.fetch(max_redirects=0)`) and HTTPX uses `follow_redirects=False`.
- **In-Memory Staging Auth State (`app/runners/auth_state_store.py`):** RAM-only Playwright `storage_state()` keyed by `(project_id, environment_id)` with TTL, metadata-only APIs, non-prod enforcement, and automatic wipe on clear/shutdown/emergency memory cleanup.
- **Central Secret Redaction & Evidence Privacy (`app/policy/redaction.py`, `app/runners/screenshot_privacy.py`):** Exact secret scrubbing, JWT/token/API-key/password/query/header/HTML sanitization, custom regex patterns, `redact_for_export()` (redaction + CSV/XLSX formula escaping), `SanitizingLogFilter`, compositor screenshot masking, auth-route warnings, and manual mask helpers.
- **Streaming API Lab (`app/runners/api.py`, `app/runners/openapi_import.py`, `app/runners/postman_import.py`):** Aborts oversized responses during streaming (`MAX_RESPONSE_BYTES`), enforces 1 MB request body cap, parses OpenAPI 3.x / Swagger 2.0 / Postman v2.1 statically, and idempotently re-syncs while preserving user assertions and custom headers.
- **Classical Deterministic Test Design (`app/ai/test_design.py`):** Equivalence partitioning, boundary value analysis, decision tables, chained state transitions, and pairwise covering arrays — zero LLM required.
- **Standardized Outcomes & Structured Logging (`app/domain/outcomes.py`, `app/domain/logging_utils.py`):** Uniform `PASS`, `FAIL`, `BLOCKED`, `ERROR`, `SKIPPED`, `INCONCLUSIVE`, `OBSERVED`, `CANCELLED` semantics plus sanitized JSON correlation logs.
- **Unified Defect Taxonomy & Accessibility Checks (`app/inspections/taxonomy.py`, `app/inspections/accessibility.py`):** Separates `severity` from `confidence`, preserves Tamil/English/Unicode/currency/brands, and checks structural accessibility (explicitly disclaiming that automated checks do not prove full WCAG compliance).
- **Visual No-JSON Workflow Builder & Form Discovery (`ui/pages/9_Workflows.py`, `app/runners/form_discovery.py`):** Read-only form discovery generates reviewable draft `ActionPlan` suggestions (zero submissions, `secret_ref` placeholders). Build, reorder, validate, approve, and run typed actions (`reload`, `clear`, `press`, `extract_text`, `{{vars.NAME}}`, `assert_not_text`, `assert_not_visible`, `assert_network_status`) without JSON, with full `Requirement → Test Case → Workflow → Run → Finding → Bug Report` traceability.
- **Auto-Explore Accessibility Integration (`app/services/site_crawl_service.py`):** Runs structural `run_a11y_rules()` checks during read-only crawling (non-exhaustive WCAG disclaimer included).
- **Cross-Platform Memory Safeguards (`app/policy/memory.py`):** Windows native Win32 telemetry + Linux `/proc/meminfo` reader (`standard`, `low_memory`, `ultra_low`, `custom`) with unconditional emergency browser cleanup.

---

## Security Boundaries (Hard Rails)
- Loopback-only binding (`127.0.0.1`), per-install bearer token (`data/.app_token`), cross-project `404` isolation, cross-environment session isolation.
- Non-overridable `ENABLE_TELEMETRY=false`, `ALLOW_PRODUCTION=false`, and `EMERGENCY_CLEANUP_ENABLED=true`.
- **No cookie/token persistence** to SQLite, logs, CSV/XLSX exports, or disk.
- Out of scope: penetration testing, CAPTCHA bypass, load testing, production mutations, autonomous bug submission, multi-tenant SaaS, iOS execution on Windows.
- See [SECURITY.md](SECURITY.md) for the full threat model and residual risks.

---

## Quick Start

### Windows (PowerShell)
```powershell
.\scripts\setup.ps1
.\scripts\start.ps1
# Optional stop / backup:
.\scripts\stop.ps1
.\scripts\backup.ps1
```

### Linux / macOS (Bash)
```bash
chmod +x scripts/setup.sh scripts/start.sh
./scripts/setup.sh
./scripts/start.sh
```

### GitHub Codespaces (2-core / 8 GB RAM)
1. Click **Code → Codespaces → Create codespace on `main`**.
2. Run `./scripts/start.sh` (and optionally start the synthetic demo AUT on port `9001`).
3. Open forwarded port `8501` (**keep all ports `Private`**). Stop the Codespace when finished to save quota.

### Docker Compose (Loopback-only `127.0.0.1` ports)
```bash
# Minimal mode (API :8000 + UI :8501, AI_PROVIDER=disabled, ENABLE_BROWSER=false)
docker compose up --build

# Include local synthetic demo AUT (:9001)
docker compose --profile demo up --build
```
*Note: Default `docker-compose.yml` sets `INSTALL_PLAYWRIGHT=false` to keep images lightweight; set `INSTALL_PLAYWRIGHT=true` build arg for containerized Chromium testing.*

### Optional Local Ollama (Experimental)
```ini
AI_PROVIDER=ollama
OLLAMA_MODEL=qwen2.5:1.5b
MEMORY_PROFILE=low_memory
AI_CONTEXT_TOKENS=1536
AI_CASE_BATCH=1
```
Always review every AI draft manually. On CPU-only 8 GB laptops, larger 4B+ models frequently time out.

---

## Evaluation Summary (Honest Separation)

| Suite | Scope | Status | Result |
|---|---|---|---|
| **Baseline Audit (`b8927e8`)** | Full suite before Phase 1 | Historical | `3 failed, 100 passed, 1 deselected`, `89%` cov (`.env` isolation bug fixed) |
| **Phase 3 Deterministic Test Design** ([eval](eval/hybrid_ai_eval_results.json)) | Dev (5 reqs, 38 cases) & Holdout (5 reqs, 25 cases) | **PASS** | **`100%` schema valid, `100%` traceability, `0` blocked contradictions, `0.80 ms` holdout median** |
| **Final Release-Gate Suite (`feat/release-quality-hardening`)** ([log](docs/improvement/raw_logs/final_v12_release_gate_pytest.log)) | Uninterrupted full suite (`-m "not ollama"`) | **PASS** | **`166 passed, 0 failed, 1 deselected, 1 warning`, `89%` cov (`9,225` stmts)** |
| **Security Gates (Bandit / pip-audit / Gitleaks)** | Static, CVE & secret scanning ([report](docs/improvement/SECURITY_AUDIT_REPORT.md)) | **PASS (local) / CI** | **Bandit `0` High/Med; `pip-audit` `0` actionable (`CVE-2026-137940` documented); Gitleaks `v8.24.2` blocking in CI** |
| **AI Reliability Dev-30 & Holdout-10 (`v3.2`)** ([report](eval/AI_RELIABILITY_REPORT.md)) | Deterministic engine vs live `qwen2.5:1.5b` holdout-6 | **MIXED** | **Det: `100%` valid/trace, `0` blocked/vague/misclassified, `1.3–3.6%` dup; Live `qwen2.5:1.5b`: `6/6` ok, `0` blocked, `5/10` vague (`NFR-07 FAIL/EXPERIMENTAL`)** |
| **Phase 4 Pilot Scenarios (5 synthetic)** ([results](docs/pilots/PILOT_RESULTS.md)) | Automated ground-truth vs external humans | **5/5 auto / NOT RUN human** | **`100%` recall on Pilots 3 & 5, Tamil/₹/™ preserved; `0` human pilot participants yet** |
| **Cold Startup (5-rep post-lazy-import)** ([eval](eval/post_integration_perf_benchmark.json)) | Windows 8 GB host (`92%` RAM) | **IMPROVED** | **Cold import `6444.73 → 3091.57 ms` (−52%), RSS `108.5 → 86.0 MB` (−21%)** |
| **Corrected 34-Scenario Defect Eval** ([eval](eval/pilot_hardening_corrected_results.json)) | Historical synthetic benchmark | Historical | `26 TP, 0 FP, 0 FN, 8 TN` (`100%` P/R/F1) |
| **Blind 54-Scenario Holdout** ([eval](eval/blind_holdout_results.json)) | Historical unseen benchmark | Historical | `33 TP, 1 FP, 4 FN, 16 TN` (`97.1%` P / `89.2%` R / `93.0%` F1) |
| **Functional Acceptance Suite (15 scenarios / 19 records)** ([report](docs/improvement/FUNCTIONAL_ACCEPTANCE_REPORT.md)) | Unmodified `sample_qa_site` + working variant (`AI_PROVIDER=disabled`) | **PASS** | **`4 TP, 14 TN, 0 FP, 0 FN, 1 NEEDS_REQUIREMENT_CLARIFICATION, 100% evidence` (after `ACC-02` locator fix)** |
| **Blind Functional Eval (Dev + Held-Out)** ([eval](eval/functional_blind_eval_results.json)) | Unseen Library Catalog (`n=5`) & Support Ticket Portal (`n=8`) | **PASS** | **Dev `1.00/1.00/1.00`, Holdout `1.00/1.00/1.00` P/R/F1, `2/2` valid draft form suggestions, `100%` evidence** |
| **Live LLM Generation (`NFR-07`)** ([eval](eval/phase1b_evaluation_summary.json)) | `qwen2.5:1.5b` live 30-case run | **FAILED / EXPERIMENTAL** | **`7/30` usable (`23.3%`)**, `66.6/100` avg on 23 returned, `7` bleed, `1` timeout, `1319.14 s` |
| **30-Min Persistent-Browser Soak** ([eval](eval/soak_30m_live_results.json)) | Historical 172-cycle Windows run | Historical | Chromium `213.4 MB → 0.0 MB` on close; Python RSS slope `-0.577 MB/cycle` |

*See [docs/improvement/PRODUCTION_INTEGRATION_REPORT.md](docs/improvement/PRODUCTION_INTEGRATION_REPORT.md) and [docs/improvement/INDEPENDENT_VALIDATION_REPORT.md](docs/improvement/INDEPENDENT_VALIDATION_REPORT.md) for full verification details.*

---

## Supported Hardware & OS
- **Primary target:** Windows 10/11 x64, 8 GB RAM, CPU-only (`MEMORY_PROFILE=low_memory`).
- **Secondary:** Linux x64 / macOS / Docker / GitHub Codespaces (2-core / 8 GB).

## Documentation
- [Production Integration Report](docs/improvement/PRODUCTION_INTEGRATION_REPORT.md)
- [Independent Validation Report](docs/improvement/INDEPENDENT_VALIDATION_REPORT.md)
- [Baseline Audit](docs/improvement/BASELINE_AUDIT.md)
- [Final Engineering Report](docs/improvement/FINAL_ENGINEERING_REPORT.md)
- [Security Policy & Threat Model](SECURITY.md)
- [Contributing Guide](CONTRIBUTING.md)
- [Changelog](CHANGELOG.md)
- [Daily Tester Guide](docs/DAILY_TESTER_GUIDE.md)
- [Limitations & Troubleshooting](docs/LIMITATIONS_AND_TROUBLESHOOTING.md)
- [Windows Install Guide](docs/WINDOWS_INSTALL_GUIDE.md)
- [First Pilot Checklist](docs/FIRST_PILOT_CHECKLIST.md)
- [Manual vs Assisted Comparison Template](docs/MANUAL_VS_ASSISTED_COMPARISON_TEMPLATE.md)
- [Portfolio Demo & Validation Protocol](docs/improvement/PORTFOLIO_DEMO_AND_VALIDATION_PROTOCOL.md)
- [Architecture Overview](docs/architecture.md)

## Known Limitations & Roadmap
- Small local LLMs (`qwen2.5:1.5b`) do not meet `NFR-07` (80% usable drafts); classical deterministic generators fill the gap offline.
- Automated CSS selector screenshot masking cannot guarantee full PII redaction (canvas/images/plain labels require manual review).
- Automated accessibility checks are structural only — not a substitute for full WCAG / screen-reader audits.
- **Roadmap:** Optional local `axe-core` bundle injection, expanded multi-viewport visual regression UI, and independent human pilot comparisons.

## License
[MIT License](LICENSE)
