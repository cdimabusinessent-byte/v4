param(
    [string]$BindAddress = "0.0.0.0",
    [int]$Port = 8001,
    [switch]$Reload
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot

$env:PYTHONPATH = $ProjectRoot

$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    $PythonCmd = Get-Command python -ErrorAction SilentlyContinue
    if ($null -eq $PythonCmd) {
        throw "Python executable not found. Create venv or install Python on PATH first."
    }
    $PythonExe = $PythonCmd.Source
}

$UvicornArgs = @(
    "-m", "uvicorn",
    "app.main:app",
    "--app-dir", $ProjectRoot,
    "--host", $BindAddress,
    "--port", "$Port"
)

if ($Reload.IsPresent) {
    $UvicornArgs += "--reload"
}

Write-Host "Starting Beacon V4 from: $ProjectRoot"
Write-Host "Using Python: $PythonExe"
Write-Host "URL: http://$BindAddress`:$Port"

Write-Host "Applying database migrations..."
& $PythonExe -m alembic upgrade head

& $PythonExe @UvicornArgs