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
    $PythonCmd = Get-Command python -ErrorAction SilentlyContinue
    if ($null -eq $PythonCmd) {
        throw "Python executable not found. Create .venv or install Python on PATH first."
    }
    $PythonExe = $PythonCmd.Source
}

$EnvFile = Join-Path $ProjectRoot ".env"
if (-not (Test-Path $EnvFile)) {
    $EnvExample = Join-Path $ProjectRoot ".env.example"
    if (Test-Path $EnvExample) {
        Copy-Item $EnvExample $EnvFile
        Write-Host "Created .env from .env.example (fill in secrets as needed)."
    } else {
        Write-Host ".env not found; using built-in defaults."
    }
    $EnvLocal = Join-Path $ProjectRoot ".env.local"
    if (Test-Path $EnvLocal) {
        Get-Content $EnvLocal | Add-Content $EnvFile
        Write-Host "Merged .env.local into .env."
    }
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
