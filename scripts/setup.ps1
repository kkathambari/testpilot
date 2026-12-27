<#
.SYNOPSIS
    Safe non-privileged setup helper for TestPilot AI on Windows (Foundation + Phase 1).
    Detects Python 3.11/3.12 and Ollama; installs packages into .venv; runs Alembic migrations.
#>
param(
    [switch]$SkipOllamaPull
)

$ErrorActionPreference = "Stop"
$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $RepoRoot

Write-Host "=== TestPilot AI Setup (Foundation + Phase 1) ===" -ForegroundColor Cyan

# Locate Python 3.12 or 3.11 without modifying system settings
$VenvPy = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
    if (Get-Command uv -ErrorAction SilentlyContinue) {
        Write-Host "Creating .venv with Python 3.12 via uv..."
        uv venv --python 3.12 .venv
    } elseif (Get-Command py -ErrorAction SilentlyContinue) {
        Write-Host "Creating .venv with py -3.12..."
        py -3.12 -m venv .venv
    } else {
        throw "Could not find uv or Python 3.11/3.12 launcher. Install Python 3.12 first."
    }
}

if (Test-Path (Join-Path $RepoRoot "requirements.lock")) {
    Write-Host "Installing locked dependencies..."
    & $VenvPy -m pip install --upgrade pip
    & $VenvPy -m pip install -r requirements.lock
} else {
    Write-Host "Installing dependencies from pyproject.toml..."
    & $VenvPy -m pip install -e ".[dev]"
}

if (-not (Test-Path (Join-Path $RepoRoot ".env"))) {
    Copy-Item (Join-Path $RepoRoot ".env.example") (Join-Path $RepoRoot ".env")
    Write-Host "Created .env from .env.example"
}

Write-Host "Applying database migrations..."
& $VenvPy -m alembic upgrade head

if (Get-Command ollama -ErrorAction SilentlyContinue) {
    Write-Host "Ollama CLI detected."
    if (-not $SkipOllamaPull) {
        $confirm = Read-Host "Pull default model 'qwen3:4b-instruct-2507-q4_K_M' (~2.5 GB)? [y/N]"
        if ($confirm -match "^[yY]") {
            ollama pull qwen3:4b-instruct-2507-q4_K_M
        }
    }
} else {
    Write-Warning "Ollama not found. Install Ollama separately from https://ollama.com for local LLM inference. Manual workflows work without it."
}

Write-Host "Setup complete. Run .\scripts\start.ps1 to launch TestPilot AI." -ForegroundColor Green
