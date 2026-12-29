#!/usr/bin/env bash
# Cross-platform Linux/macOS bootstrap for TestPilot AI (mirrors scripts/setup.ps1).
set -euo pipefail

PYTHON_BIN="${PYTHON_BIN:-python3}"

if [ ! -d ".venv" ]; then
  "$PYTHON_BIN" -m venv .venv
fi

.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e ".[dev]"

if [ ! -f ".env" ]; then
  cp .env.example .env
  echo "Created .env from .env.example (AI_PROVIDER=disabled by default)."
fi

.venv/bin/alembic upgrade head
echo "Setup complete. Run ./scripts/start.sh to launch API, worker, and UI."
echo "Optional browser engine: .venv/bin/python -m pip install playwright && .venv/bin/python -m playwright install chromium"
