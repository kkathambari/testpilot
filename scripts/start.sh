#!/usr/bin/env bash
# Cross-platform Linux/macOS launcher for TestPilot AI (loopback 127.0.0.1 only).
set -euo pipefail

HOST="${APP_HOST:-127.0.0.1}"
API_PORT="${API_PORT:-8000}"
UI_PORT="${UI_PORT:-8501}"

.venv/bin/uvicorn app.main:app --host "$HOST" --port "$API_PORT" &
API_PID=$!

.venv/bin/python -m app.jobs.worker &
WORKER_PID=$!

trap 'kill "$API_PID" "$WORKER_PID" 2>/dev/null || true' EXIT INT TERM

echo "TestPilot AI API: http://${HOST}:${API_PORT}/docs"
echo "TestPilot AI UI:  http://${HOST}:${UI_PORT}"
.venv/bin/streamlit run ui/Home.py --server.address "$HOST" --server.port "$UI_PORT" --server.headless true
