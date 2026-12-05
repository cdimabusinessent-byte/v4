param(
    [string]$BindAddress = "127.0.0.1",
    [int]$Port = 8000,
    [switch]$OpenBrowser
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot

$env:PYTHONPATH = $ProjectRoot

$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    throw "Python executable not found at $PythonExe. Create .venv and install requirements first."
}

$EnvFile = Join-Path $ProjectRoot ".env"
if (-not (Test-Path $EnvFile)) {
    throw ".env not found at $EnvFile. Copy .env.example or .env.production.example first."
}

$Url = "http://{0}:{1}" -f $BindAddress, $Port
$HealthUrl = "$Url/health"
$LoginUrl = "$Url/login"
$UvicornArgs = @(
    "-m", "uvicorn",
    "app.main:app",
    "--app-dir", $ProjectRoot,
    "--host", $BindAddress,
    "--port", "$Port"
)

Write-Host "Starting Beacon V4 production launcher from: $ProjectRoot"
Write-Host "Using Python: $PythonExe"
Write-Host "Listening on: $Url"
Write-Host "Reload mode: disabled"

Write-Host "Applying database migrations..."
& $PythonExe -m alembic upgrade head

if ($OpenBrowser.IsPresent) {
    # Open the browser only after the local server is actually responding.
    Start-Job -ArgumentList $HealthUrl, $LoginUrl -ScriptBlock {
        param($ProbeUrl, $BrowserUrl)

        $ErrorActionPreference = "SilentlyContinue"
        for ($attempt = 1; $attempt -le 60; $attempt++) {
            try {
                Invoke-WebRequest -UseBasicParsing -Uri $ProbeUrl -TimeoutSec 1 | Out-Null
                Start-Process $BrowserUrl | Out-Null
                break
            } catch {
                Start-Sleep -Seconds 1
            }
        }
    } | Out-Null
}

& $PythonExe @UvicornArgs
