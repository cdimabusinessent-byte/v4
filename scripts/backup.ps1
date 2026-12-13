# Write and verify a backup. Works for PostgreSQL and for the SQLite desktop mode.
# The target file must not exist; a second run never overwrites a backup.
param(
    [Parameter(Mandatory = $true)][string]$Destination,
    [string]$DatabaseUrl = ""
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$Destination = [System.IO.Path]::GetFullPath($Destination)

$python = Join-Path $projectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    $python = "python"
}

$arguments = @("-m", "tools.portability", "backup", "--destination", $Destination)
if ($DatabaseUrl) {
    $arguments += @("--database-url", $DatabaseUrl)
}

Push-Location $projectRoot
try {
    & $python @arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Backup failed with exit code $LASTEXITCODE."
    }
}
finally {
    Pop-Location
}

Write-Host "Backup written and verified: $Destination"
