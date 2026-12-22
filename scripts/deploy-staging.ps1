<#
  Deploys origin/main to the staging copy of SIVART on http://127.0.0.1:8100 (docs/staging.md).

  Does nothing when staging is healthy and already on the newest commit. Otherwise: stop staging,
  fast-forward, install, migrate, build, start, health check. Never touches the real install.
#>
param(
    [string]$Dir = "D:\App Development\SIVART-staging",
    [switch]$Force,
    [switch]$Stop
)
$ErrorActionPreference = "Stop"
$codeRoot = Split-Path -Parent $PSScriptRoot
$port = 8100
$state = Join-Path $env:LOCALAPPDATA "SIVART-staging"
$log = Join-Path $state "deploy.log"
$shaFile = Join-Path $state "deployed-sha"
$python = Join-Path $Dir ".venv\Scripts\python.exe"
New-Item -ItemType Directory -Force $state, (Join-Path $state "vault\Inbox") | Out-Null
$env:Path = ([Environment]::GetEnvironmentVariable("Path", "Machine"), [Environment]::GetEnvironmentVariable("Path", "User"),
    "C:\Program Files\WinGet\Links", "C:\Program Files\Docker\Docker\resources\bin") -join ";"
$env:GIT_TERMINAL_PROMPT = "0"
$env:GCM_INTERACTIVE = "never"

function Write-Log($message) { "$(Get-Date -Format s) $message" | Add-Content -Path $log }
function Invoke-Step($name, [scriptblock]$command) {
    & $command *>> $log
    if ($LASTEXITCODE -ne 0) { throw "$name failed (exit $LASTEXITCODE)" }
}
# Only processes started from the staging virtualenv: the real API and worker never match.
function Get-StagingProcess {
    Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" |
        Where-Object { $_.CommandLine -and $_.CommandLine.Contains($python) }
}
function Stop-Staging {
    foreach ($process in Get-StagingProcess) { taskkill /PID $process.ProcessId /T /F *> $null }
}
function Test-Healthy {
    try { $null = Invoke-RestMethod "http://127.0.0.1:$port/health/ready" -TimeoutSec 5 } catch { return $false }
    [bool](Get-StagingProcess | Where-Object { $_.CommandLine -like "*apps.worker.main*" })
}
function Start-Staging($name, $arguments) {
    Start-Process $python -ArgumentList $arguments -WorkingDirectory $Dir -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $state "$name.out.log") -RedirectStandardError (Join-Path $state "$name.err.log")
}

if ($Stop) { Stop-Staging; Write-Log "stopped"; exit 0 }

try {
    if (-not (Test-Path (Join-Path $Dir ".git"))) {
        $remote = git -C $codeRoot remote get-url origin
        Invoke-Step "clone" { git clone --quiet --branch main $remote $Dir }
    }
    $branch = git -C $Dir symbolic-ref --short -q HEAD
    if ($branch -ne "main") { throw "staging clone is on '$branch', not main" }
    Invoke-Step "fetch" { git -C $Dir fetch --quiet origin main }
    Invoke-Step "fast-forward" { git -C $Dir merge --ff-only --quiet origin/main }
    $sha = git -C $Dir rev-parse HEAD
    $deployed = if (Test-Path $shaFile) { Get-Content $shaFile -Raw } else { "" }
    if (-not $Force -and $sha -eq $deployed.Trim() -and (Test-Healthy)) { exit 0 }

    Write-Log "deploying $sha"
    Stop-Staging
    Remove-Item $shaFile -ErrorAction SilentlyContinue
    if (Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue) {
        throw "port $port is taken by another program"
    }
    Set-Location $Dir
    Invoke-Step "uv sync" { uv sync --frozen }
    if (-not (Test-Path (Join-Path $Dir ".env"))) {
        Push-Location $codeRoot
        try {
            Invoke-Step "env" { & $python -m scripts.staging_env $Dir (Join-Path $state "vault") (Join-Path $state "tokens") }
        } finally { Pop-Location }
    }
    Invoke-Step "database" {
        docker compose -p sivart-staging --project-directory $Dir --env-file (Join-Path $Dir ".env") `
            -f (Join-Path $Dir "compose.yaml") -f (Join-Path $PSScriptRoot "compose.staging.yaml") up -d --wait postgres
    }
    Invoke-Step "migrate" { & $python -m alembic upgrade head }
    Invoke-Step "app role" { & $python -m scripts.provision_db_role --strict }
    Set-Location (Join-Path $Dir "apps\web")
    Invoke-Step "npm ci" { npm ci --no-audit --no-fund }
    Invoke-Step "web build" { npm run build }
    Set-Location $Dir

    Start-Staging "api" "-m uvicorn apps.api.main:create_app --factory --no-proxy-headers --host 127.0.0.1 --port $port"
    Start-Staging "worker" "-m apps.worker.main --serve"
    for ($i = 0; $i -lt 90 -and -not (Test-Healthy); $i++) { Start-Sleep 1 }
    Start-Sleep 3 # a worker that cannot take its lock exits at once
    if (-not (Test-Healthy)) { throw "health check failed; see $state" }
    Set-Content -Path $shaFile -Value $sha
    Write-Log "healthy at http://127.0.0.1:$port ($sha)"
} catch {
    Write-Log "FAILED: $($_.Exception.Message)"
    exit 1
}
