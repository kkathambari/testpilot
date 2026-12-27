<#
.SYNOPSIS
    Starts TestPilot AI locally on loopback: FastAPI (8000), worker, and Streamlit UI (8501).
#>
param(
    [int]$ApiPort = 8000,
    [int]$UiPort = 8501
)

$ErrorActionPreference = "Stop"
$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$VenvPy = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$DataDir = Join-Path $RepoRoot "data"
$PidFile = Join-Path $DataDir "processes.json"

if (-not (Test-Path $VenvPy)) {
    throw "Virtual environment not found. Run .\scripts\setup.ps1 first."
}

New-Item -ItemType Directory -Force -Path $DataDir | Out-Null

# Ensure migrations are up to date
& $VenvPy -m alembic upgrade head

$env:APP_HOST = "127.0.0.1"
$env:API_PORT = "$ApiPort"
$env:UI_PORT = "$UiPort"
$env:DATA_DIR = $DataDir
$env:STREAMLIT_BROWSER_GATHER_USAGE_STATS = "false"

Write-Host "Starting FastAPI service on http://127.0.0.1:$ApiPort ..."
$ApiProc = Start-Process -FilePath $VenvPy `
    -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "$ApiPort" `
    -WorkingDirectory $RepoRoot -PassThru -WindowStyle Minimized

Start-Sleep -Seconds 2

# Quick liveness check
$Healthy = $false
for ($i = 0; $i -lt 10; $i++) {
    try {
        $resp = Invoke-RestMethod -Uri "http://127.0.0.1:$ApiPort/healthz" -TimeoutSec 2
        if ($resp.status -eq "ok") { $Healthy = $true; break }
    } catch { Start-Sleep -Seconds 1 }
}
if (-not $Healthy) {
    Stop-Process -Id $ApiProc.Id -ErrorAction SilentlyContinue
    throw "API failed healthz check on port $ApiPort."
}

Write-Host "Starting durable job worker..."
$WorkerProc = Start-Process -FilePath $VenvPy `
    -ArgumentList "-m", "app.jobs.worker" `
    -WorkingDirectory $RepoRoot -PassThru -WindowStyle Minimized

Write-Host "Starting Streamlit UI on http://127.0.0.1:$UiPort ..."
$UiProc = Start-Process -FilePath $VenvPy `
    -ArgumentList "-m", "streamlit", "run", "ui/Home.py", "--server.address", "127.0.0.1", "--server.port", "$UiPort", "--server.headless", "true", "--browser.gatherUsageStats", "false" `
    -WorkingDirectory $RepoRoot -PassThru -WindowStyle Minimized

@{
    api_pid = $ApiProc.Id
    worker_pid = $WorkerProc.Id
    ui_pid = $UiProc.Id
    api_port = $ApiPort
    ui_port = $UiPort
    started_at = (Get-Date).ToUniversalTime().ToString("o")
} | ConvertTo-Json | Set-Content -Path $PidFile -Encoding UTF8

Write-Host "TestPilot AI is running!" -ForegroundColor Green
Write-Host "  UI:  http://127.0.0.1:$UiPort"
Write-Host "  API: http://127.0.0.1:$ApiPort/docs"
Write-Host "Run .\scripts\stop.ps1 to stop all processes."
