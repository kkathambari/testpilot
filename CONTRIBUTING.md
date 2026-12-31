# Contributing to TestPilot AI

Thank you for contributing to TestPilot AI. Because this is a security-sensitive, local-first QA workstation, every change must preserve its core safety boundaries.

## Non-Negotiable Engineering Rules
- Keep loopback-only defaults (`127.0.0.1`), bearer token authentication, and cross-project `404` isolation.
- Never weaken `ENABLE_TELEMETRY=false`, `ALLOW_PRODUCTION=false`, or `EMERGENCY_CLEANUP_ENABLED=true`.
- Keep `AI_PROVIDER=disabled` working with zero cloud AI dependencies.
- Never persist cookies, bearer tokens, passwords, or private company data to SQLite, logs, screenshots, or Git.
- Never contact external hosts inside automated tests; use local synthetic HTTP servers (`127.0.0.1`).
- Never modify frozen evaluation datasets to inflate metrics.

## Local Development Setup
```powershell
.\scripts\setup.ps1
# or on Linux/macOS:
./scripts/setup.sh
```

## Verification Checks Before Opening a PR
```bash
python -m ruff check app ui demo tests
python -m mypy app
python -m pytest -m "not ollama" -q --cov=app --cov-report=term-missing
```

## Commit Style
Use small, focused conventional commits (`feat:`, `fix:`, `security:`, `reliability:`, `ai:`, `docs:`, `ci:`, `test:`).
