# Staging copy (Windows)

A second copy of SIVART that follows `main`, for trying merged changes before using them. This computer only.

| | Real install | Staging |
|---|---|---|
| Folder | the repo you work in | `D:\App Development\SIVART-staging` |
| Web app | `http://127.0.0.1:5173` or `:8000` | `http://127.0.0.1:8100` |
| Postgres | project `sivart`, port 5432 | project `sivart-staging`, port 5433 |
| Vault, sign-in files, logs | yours | `%LOCALAPPDATA%\SIVART-staging\` |

The staging `.env` is created on the first deploy with its own random secrets. Sign in with the `OWNER_API_TOKEN`
in that file. No desktop app and no calendar accounts are set up.

## Deploy

```powershell
.\scripts\deploy-staging.ps1          # deploys only if main moved or staging is unhealthy
.\scripts\deploy-staging.ps1 -Force   # redeploy anyway
.\scripts\deploy-staging.ps1 -Stop    # stop the staging API and worker
```

To run it every 10 minutes and at logon:

```powershell
$script = "D:\App Development\SIVART-staging\scripts\deploy-staging.ps1"
$python = "D:\App Development\SIVART-staging\.venv\Scripts\pythonw.exe"   # exists after the first deploy
$runner = "D:\App Development\SIVART-staging\scripts\run_hidden.py"
$action = New-ScheduledTaskAction -Execute $python -Argument "`"$runner`" `"$((Get-Command pwsh).Source)`" -NoProfile -ExecutionPolicy Bypass -File `"$script`""
$every = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 10)
$logon = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName 'SIVART staging' -Action $action -Trigger $every, $logon -Settings $settings
```

Docker Desktop must be running; if it is not, the deploy fails and the next run tries again.

## Good to know

- Browser cookies ignore ports, so signing in to `127.0.0.1:8100` signs you out of `127.0.0.1:8000`, and the reverse.
  Open staging as `http://localhost:8100` to keep both sessions.
- The staging `.env` sets `COMPOSE_PROJECT_NAME=sivart-staging`, and `BACKEND_NETWORK=sivart_staging_backend`, so a bare `docker compose` in that folder cannot
  touch the real database. A staging `.env` created before this line needs it added once.
- A failed deploy shows as a non-zero **Last Run Result** on the task.
- The deploy log is `%LOCALAPPDATA%\SIVART-staging\deploy.log`; API and worker logs sit beside it.
- Remove: `Unregister-ScheduledTask 'SIVART staging'`, `-Stop`, then
  `docker compose -p sivart-staging down -v` (deletes the staging database only) and delete both folders above.
