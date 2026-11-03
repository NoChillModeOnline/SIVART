<#
  Run the desktop app in dev mode with its settings taken from .env.

  This script copies only the two non-secret settings below into the environment and starts
  `npm run tauri dev`. It never reads the owner token: the app's Rust side reads OWNER_API_TOKEN from
  .env itself at launch and signs in with it (see docs/sivart-desktop.md).

    SIVART_APPROVED_ROOTS  folders the app may read for context files (falls back to REPO_ROOTS)
    SIVART_API_URL         optional; must be plain http on this machine

  Usage (from the repo root):  .\scripts\desktop-dev.ps1
#>
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$envFile = Join-Path $root ".env"
$wanted = @("SIVART_APPROVED_ROOTS", "REPO_ROOTS", "SIVART_API_URL")
$found = @{}

if (Test-Path $envFile) {
    foreach ($line in Get-Content $envFile) {
        if ($line -match '^\s*([A-Z_]+)=(.*)$' -and $wanted -contains $Matches[1]) {
            $found[$Matches[1]] = $Matches[2].Trim().Trim('"')
        }
    }
} else {
    Write-Warning ".env not found at $envFile; relying on variables already set in this window."
}

if ($found["SIVART_APPROVED_ROOTS"]) { $env:SIVART_APPROVED_ROOTS = $found["SIVART_APPROVED_ROOTS"] }
elseif ($found["REPO_ROOTS"]) { $env:SIVART_APPROVED_ROOTS = $found["REPO_ROOTS"] }
if ($found["SIVART_API_URL"]) { $env:SIVART_API_URL = $found["SIVART_API_URL"] }

if (-not $env:SIVART_APPROVED_ROOTS) {
    Write-Warning "SIVART_APPROVED_ROOTS is not set; the context pane will say the folder is not approved."
} else {
    Write-Host "SIVART_APPROVED_ROOTS = $env:SIVART_APPROVED_ROOTS"
}

Set-Location (Join-Path $root "apps\desktop")
npm run tauri dev
