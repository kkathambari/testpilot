<#
.SYNOPSIS
    Gracefully stops TestPilot AI processes started by start.ps1.
#>
$ErrorActionPreference = "Continue"
$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$PidFile = Join-Path $RepoRoot "data\processes.json"

if (-not (Test-Path $PidFile)) {
    Write-Host "No running TestPilot AI process record found."
    exit 0
}

$Info = Get-Content $PidFile -Raw | ConvertFrom-Json
foreach ($name in @("ui_pid", "worker_pid", "api_pid")) {
    $procId = $Info.$name
    if ($procId) {
        $p = Get-Process -Id $procId -ErrorAction SilentlyContinue
        if ($p) {
            Write-Host "Stopping $name (PID $procId)..."
            Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
        }
    }
}

Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
Write-Host "TestPilot AI stopped." -ForegroundColor Green
