# Restore a backup into an EMPTY PostgreSQL database.
# This script never restores over a database that already has tables.
param(
    [Parameter(Mandatory = $true)][string]$Backup,
    [Parameter(Mandatory = $true)][string]$DatabaseUrl,
    [Parameter(Mandatory = $true)][string]$ConfirmText
)

$ErrorActionPreference = "Stop"

if ($ConfirmText -ne "restore") {
    throw "Restore cancelled. Pass -ConfirmText restore to confirm."
}

$projectRoot = Split-Path -Parent $PSScriptRoot
$Backup = [System.IO.Path]::GetFullPath($Backup)
if (-not (Test-Path $Backup)) {
    throw "Backup file not found: $Backup"
}

$python = Join-Path $projectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    $python = "python"
}

Push-Location $projectRoot
try {
    Write-Host "Take a fresh backup of the current database before you continue."
    & $python -m tools.portability restore --backup $Backup --database-url $DatabaseUrl
    if ($LASTEXITCODE -ne 0) {
        throw "Restore failed with exit code $LASTEXITCODE."
    }
}
finally {
    Pop-Location
}

Write-Host "Restore finished. Run: python -m alembic upgrade head, then check /health."
