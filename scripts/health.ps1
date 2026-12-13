# Check that the web tier answers /health. Prints JSON and sets the exit code.
param(
    [string]$Url = "http://127.0.0.1:7860",
    [double]$TimeoutSeconds = 10
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot

$python = Join-Path $projectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    $python = "python"
}

Push-Location $projectRoot
try {
    & $python -m tools.portability health --url $Url --timeout $TimeoutSeconds
    if ($LASTEXITCODE -ne 0) {
        throw "Health check failed with exit code $LASTEXITCODE."
    }
}
finally {
    Pop-Location
}
