<#
.SYNOPSIS
    Creates a consistent local SQLite online backup using Python's sqlite3.backup API.
#>
param(
    [string]$DataDir = "data"
)

$ErrorActionPreference = "Stop"
$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$VenvPy = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$DbPath = Join-Path $RepoRoot "$DataDir\testpilot.db"
$BackupDir = Join-Path $RepoRoot "$DataDir\backups"

if (-not (Test-Path $DbPath)) {
    throw "Database not found at $DbPath"
}

New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null
$Stamp = (Get-Date).ToUniversalTime().ToString("yyyyMMdd_HHmmss")
$Dest = Join-Path $BackupDir "testpilot_backup_$Stamp.db"

& $VenvPy -c "import sqlite3; src=sqlite3.connect(r'$DbPath'); dst=sqlite3.connect(r'$Dest'); src.backup(dst); assert dst.execute('PRAGMA integrity_check').fetchone()[0]=='ok'; dst.close(); src.close(); print('Backup verified:', r'$Dest')"
