<#
  One-click start for SIVART OS: database, API, worker, then the desktop app.

  Starts only what is not already running, waits until each part is ready, and when you close the
  desktop window it stops the API and worker it started (so nothing stale is left holding port 8000).
  Logs go to %LOCALAPPDATA%\SIVART\logs. Double-click "Start SIVART.bat" at the repo root, or run
  .\scripts\start-sivart.ps1 from anywhere.
#>
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

# Fresh PATH (shortcuts and old terminals miss tools installed later), plus uv, cargo and Docker.
$env:Path = ([Environment]::GetEnvironmentVariable("Path", "Machine"), [Environment]::GetEnvironmentVariable("Path", "User"),
    "$env:USERPROFILE\.cargo\bin", "C:\Program Files\WinGet\Links", "C:\Program Files\Docker\Docker\resources\bin") -join ";"

$logs = Join-Path $env:LOCALAPPDATA "SIVART\logs"
New-Item -ItemType Directory -Force $logs | Out-Null
$started = @()

function Step($text) { Write-Host "==> $text" -ForegroundColor Cyan }
function Fail($text) { Write-Host "ERROR: $text" -ForegroundColor Red; Read-Host "Press Enter to close"; exit 1 }
function Test-Port($port) { [bool](Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue) }
function Wait-For($what, $seconds, [scriptblock]$ready) {
    for ($i = 0; $i -lt $seconds; $i++) { if (& $ready) { return } ; Start-Sleep 1 }
    Fail "$what did not become ready in $seconds seconds. Logs: $logs"
}
function Start-Hidden($name, $arguments) {
    Start-Process uv -ArgumentList $arguments -WorkingDirectory $root -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $logs "$name.out.log") -RedirectStandardError (Join-Path $logs "$name.err.log")
}

# This launcher runs the real install. The staging copy is run by scripts/deploy-staging.ps1 only.
if ((Split-Path -Leaf $root) -like "*-staging") {
    Fail "This is the staging copy. Start SIVART from the main folder; staging deploys by itself."
}

foreach ($tool in "uv", "docker", "npm", "cargo") {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { Fail "$tool was not found on this machine." }
}

# 1. Database (Docker Desktop first, if it is not running).
Step "Database"
docker info *> $null
if ($LASTEXITCODE -ne 0) {
    $dd = "C:\Program Files\Docker\Docker\Docker Desktop.exe"
    if (-not (Test-Path $dd)) { Fail "Docker is not running and Docker Desktop was not found." }
    Write-Host "Starting Docker Desktop..."
    Start-Process $dd
    Wait-For "Docker" 180 { docker info *> $null; $LASTEXITCODE -eq 0 }
}
docker compose up -d --wait postgres
if ($LASTEXITCODE -ne 0) { Fail "The database did not start (docker compose up failed)." }

# 2. API.
Step "API"
if (Test-Port 8000) {
    Write-Host "Already running on port 8000."
} else {
    $started += Start-Hidden "api" "run uvicorn apps.api.main:create_app --factory --no-proxy-headers"
    Wait-For "The API" 90 { Test-Port 8000 }
}

# 3. Ollama, if it is installed and not already answering (the app finds the installed model by itself).
Step "Ollama"
$ollama = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
if (Test-Port 11434) {
    Write-Host "Already running."
} elseif (Test-Path $ollama) {
    Start-Process $ollama -ArgumentList "serve" -WindowStyle Hidden
    for ($i = 0; $i -lt 30 -and -not (Test-Port 11434); $i++) { Start-Sleep 1 }
    if (-not (Test-Port 11434)) { Write-Warning "Ollama did not start; runs will use the no-model summary." }
} else {
    Write-Host "Not installed; runs will use the no-model summary."
}

# 4. Worker (only one may run; it holds a database lock, so never start a second).
Step "Worker"
$running = Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" | Where-Object { $_.CommandLine -like "*$root\.venv\*apps.worker.main*" }
if ($running) {
    Write-Host "Already running."
} else {
    $started += Start-Hidden "worker" "run python -m apps.worker.main --serve"
    Start-Sleep 3
    # A worker that exits at once usually means one already holds the lock. Not fatal: the app has its own
    # "no worker running" banner, so open it anyway and point at the log.
    if ($started[-1].HasExited) {
        Write-Warning "The worker stopped right away (one may already be running). Details: $logs\worker.err.log"
        $started = @($started | Select-Object -SkipLast 1)
    }
}

# 5. Desktop app. Closing its window ends this script, which then stops what it started.
Step "Desktop app (close its window to stop everything)"
try {
    & (Join-Path $PSScriptRoot "desktop-dev.ps1")
} finally {
    foreach ($p in $started) {
        if (-not $p.HasExited) { taskkill /PID $p.Id /T /F *> $null }
    }
}
