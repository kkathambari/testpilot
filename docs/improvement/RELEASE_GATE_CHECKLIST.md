# Release Gate Checklist — TestPilot AI `v1.2.0`

**Branch:** `feat/release-quality-hardening`
**Status:** **NOT READY TO TAG `v1.2.0`** *(blocked by open `pip-audit` CVEs in `pypdf`/`pillow`, unpushed GitHub CI, and blocked live Ollama/Layer C review)*

| Gate | Acceptance Criterion | Status | Evidence / Blocker |
|---|---|---|---|
| G-01 | Clean working tree & isolated branch | **VERIFIED** | `feat/release-quality-hardening`, separate security & format commits |
| G-02 | `ruff check app ui demo tests` exits 0 | **VERIFIED** | `All checks passed!` (`RUFF_CHECK=0`) |
| G-03 | `ruff format --check app ui demo tests` exits 0 | **VERIFIED** | `148 files already formatted` (`ee99b7c`) |
| G-04 | `mypy app` exits 0 | **VERIFIED** | `Success: no issues found in 86 source files` |
| G-05 | Uninterrupted full `pytest -m "not ollama"` green | **VERIFIED** | **`149 passed, 0 failed, 1 deselected, 1 warning in 153.89s`**, **`89%` cov** (`9,006` stmts) on `d024090` (`docs/improvement/raw_logs/final_independent_pytest_verified.log`) |
| G-06 | Bandit static security scan (`0` High/Medium) | **VERIFIED** | `0` High, `0` Medium, `13` Low (all triaged FP) (`docs/improvement/raw_logs/bandit.log`) |
| G-07 | `pip-audit` zero known vulnerabilities | **FAILED** | **`183` advisories**: `pypdf==5.9.0` (`104`), `pillow==11.3.0` (`77`), `pytest==8.4.2` (`2`) |
| G-08 | Secret scanning (`gitleaks`) | **BLOCKED** | `gitleaks` not installed locally |
| G-09 | SSRF, read-only crawl, zip-slip, gzip-bomb & DB redaction controls | **VERIFIED** | Adversarial E2E + `test_independent_security_regressions.py` (`4/4` pass) |
| G-10 | Fair AI vs deterministic vs hybrid benchmark | **BLOCKED** | Local Ollama unreachable (`ConnectTimeout` on `127.0.0.1:11434`); deterministic-only verified |
| G-11 | Real running Streamlit UI screenshots captured & visually inspected | **VERIFIED** | `docs/screenshots/{dashboard,website_inspector,api_lab,settings_health}.png` |
| G-12 | GitHub Actions CI + Docker smoke green on pushed branch | **BLOCKED** | Branch not yet pushed (awaiting explicit user approval) |
| G-13 | Version consistency across release files | **VERIFIED** | `1.2.0` in `pyproject.toml`, `app/__init__.py`, `README.md`, `Dockerfile`, `CHANGELOG.md` |
| G-14 | Independent human pilot review (Layer C) | **NOT TESTED** | Requires real human pilot sessions; never simulated |
| G-15 | 30-minute stability soak on current commit | **NOT TESTED** | Historical soak exists from `92c63d7`; not re-run on `a4dd568` |
| G-16 | Unwired modules integrated into runtime/UI | **FAILED** | `accessibility.py`, `taxonomy.py`, `test_design.py`, `outcomes.py`, `requeue_job_bounded`, `secure_delete_file`, `apply_manual_masks` remain standalone helpers |
