# Multi-provider calendar staging

Provider setup (Entra, Google Cloud, scopes, env vars, local testing) is in [calendar-setup.md](calendar-setup.md).

Set `CALENDAR_AUTO_REFRESH_MINUTES=15` to turn on scheduled refresh. The default is off. The API
refreshes this month and next for live accounts through the same policy gate as **Refresh**, honors retry windows, and
skips accounts that need sign-in or consent. Run one API process and one worker.

## Google Calendar

1. Enable the Google Calendar API and create a **Desktop app** OAuth client in Google Cloud.
   Configure its consent screen and grant access to the intended Google accounts.
2. Configure `GOOGLE_CALENDAR_CLIENT_ID` and `GOOGLE_CALENDAR_CLIENT_SECRET` on the staging PC.
   Use a secrets store or the local environment. The callback listens on `127.0.0.1:8766`.
3. On that PC, open **Integrations → Connect Google account**, name the account, then finish
   signing in. Open **Calendar** and enable any secondary calendars you want in Integrations.
   The refresh token is stored through platform encryption outside the project.

## iCloud for Windows

Enable Calendars and Contacts in iCloud for Windows, then open classic Outlook under the Windows
user that runs SIVART. Confirm the iCloud calendar appears. Configure `ICLOUD_OUTLOOK_STORE_ID`
with the exact MAPI StoreID of that iCloud store. With classic Outlook running, the following
PowerShell command lists display names and IDs locally for selection:

```powershell
uv run --no-sync python -c 'from win32com.client import GetActiveObject; s = GetActiveObject("Outlook.Application").GetNamespace("MAPI").Stores; print(*[(x.DisplayName, x.StoreID) for x in s], sep=chr(10))'
```

Restart SIVART, select **iCloud** in Integrations, and sync. SIVART reads calendar folders only.
It uses the running Outlook session and needs no Apple password. Removing the account hides its
events. Clear the setting as well if the store should stay detached.

## Live acceptance

Apply migration 0014 before starting the API. Verify a real Exchange Online calendar, an
explicitly configured shared calendar, a Google calendar and the selected iCloud calendar.
Change a test event in each provider and confirm the new value appears after an automatic
refresh. Test revocation and one provider being unavailable without losing the other accounts.
Keep proprietary calendar data out of screenshots, logs, and test fixtures.
