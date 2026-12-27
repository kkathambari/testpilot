# TestPilot AI — Windows Installation & Setup Guide (8 GB RAM Baseline)

## 1. Prerequisites
- **OS**: Windows 10/11 x64 (`127.0.0.1` loopback only — no LAN exposure)
- **RAM**: **8 GB minimum** (verified on `7.65 GB` usable RAM, `4` logical CPUs)
- **Disk**: ~20 GB free recommended (Python venv, Playwright Chromium, local SQLite & evidence)
- **Python**: CPython `3.12.x` via `uv` (or existing `.venv` created by `scripts/setup.ps1`)
- **No paid APIs, Docker, Redis, GPU, or cloud accounts required**

## 2. First-Time Setup (Windows PowerShell)
```powershell
# 1. Run bootstrap (creates .venv, installs pinned deps, prepares data/)
.\scripts\setup.ps1

# 2. Install Playwright Chromium (required for Phases 2, 3, and 6)
.venv\Scripts\python.exe -m playwright install chromium

# 3. Create your local .env configuration (never commit .env!)
Copy-Item .env.example .env
```

Recommended `.env` settings for an **8 GB RAM laptop** (deterministic daily QA):
```env
APP_HOST=127.0.0.1
API_PORT=8000
UI_PORT=8501

# Use 'disabled' for fast, low-RAM deterministic testing (recommended daily default).
# Set AI_PROVIDER=ollama only if you want experimental local drafts (e.g. qwen2.5:1.5b).
AI_PROVIDER=disabled
OLLAMA_MODEL=qwen2.5:1.5b
AI_CONTEXT_TOKENS=2048
AI_MAX_OUTPUT_TOKENS=768
AI_CASE_BATCH=2

# Enable all verified SRS v2.0 testing modules
ENABLE_BROWSER=true
ENABLE_UI_CHECKS=true
ENABLE_API_LAB=true
ENABLE_REPORTING=true
ENABLE_AGENT=true

# Hard safety rails (must remain false)
ENABLE_TELEMETRY=false
ALLOW_PRODUCTION=false
```

## 3. Prevent Streamlit Headless Email Prompt
On first run, Streamlit may pause on an interactive `Email:` prompt even in headless mode. Pre-create the credentials file once:
```powershell
New-Item -ItemType Directory -Force -Path "$env:USERPROFILE\.streamlit" | Out-Null
"[general]`nemail = `"`"" | Set-Content "$env:USERPROFILE\.streamlit\credentials.toml" -Encoding UTF8
```

## 4. Starting & Stopping TestPilot AI
```powershell
# Start FastAPI (8000), worker, and Streamlit UI (8501)
.\scripts\start.ps1

# Stop all running processes cleanly
.\scripts\stop.ps1

# Create an online SQLite backup
.\scripts\backup.ps1
```
- UI: `http://127.0.0.1:8501`
- API OpenAPI docs: `http://127.0.0.1:8000/docs`

## 5. Safe Local Practice Fixture (Optional)
Run the included synthetic website/API target in a separate PowerShell window:
```powershell
.venv\Scripts\python.exe -m uvicorn demo.sample_qa_site.app:app --host 127.0.0.1 --port 9001
```
Visit `http://127.0.0.1:9001` (supports `?mode=clean` and `?mode=flawed`).

## 6. Reproducible Verification & Soak Commands
```powershell
# Full offline regression suite
.venv\Scripts\python.exe -m pytest -m "not ollama" -v --cov=app --cov-report=term-missing

# 15-cycle persistent browser stability check (~7.5 s)
$env:PYTHONPATH="."; .venv\Scripts\python.exe scripts\run_stability_soak.py --cycles 15

# Full 30-minute or 60-minute soak test (run unattended on your laptop)
$env:PYTHONPATH="."; .venv\Scripts\python.exe scripts\run_stability_soak.py --minutes 30 --cycles 0
$env:PYTHONPATH="."; .venv\Scripts\python.exe scripts\run_stability_soak.py --minutes 60 --cycles 0
```
