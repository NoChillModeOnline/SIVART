# ADR 0007: Unified calendar, fetched by month

- Status: accepted (2026-11-21)
- Supersedes: the sync window, account model and routes of [ADR 0006](0006-outlook-calendar-read-only.md).
  Its read-only rule, `UntrustedText`, loopback sign-in and token-handling decisions still stand.

## Context

The owner wants one read-only calendar for any mix of Microsoft (Outlook.com, Microsoft 365 work or
school) and Google (Gmail, Workspace) accounts, several per provider. Each account must connect,
reconnect and disconnect on its own. Every month the owner opens must show its events, and an
expired or unavailable account must not hide the others.

Phase 2 synced a fixed window (7 days back, 30 ahead) per account into Postgres, with
Outlook-shaped accounts and routes, and Google added later beside them. Months outside the window
were empty, and the account model had no confirmed email, no sign-in hint and no meeting link.

## Decision

1. **Connections.** A new package, `packages/calendar`, replaces `packages/integrations/outlook`.
   A *connection* is one provider account, identified by `(provider, subject)`:
   - Microsoft: MSAL's home account id.
   - Google: a UUID derived from the OpenID `sub`.

   The email the provider confirmed at sign-in is stored for display and used as the sign-in hint
   on reconnect. It never identifies or merges connections. Signing in again to the same account
   revives its row; another account becomes a new row.

2. **Months on demand.** `calendar.fetch_month` (`external_read`) reads one connection's enabled
   calendars for one calendar month and replaces that month in `calendar_month_events`.
   - The window is padded one day each side, so every time zone's view of the month is covered.
   - It runs only through `ActionGate` and `Executor`.
   - It is allowlisted in `apps/api/main.py`, mounted in the gate registry only, and never
     proposable by a model.
   - `MonthService` fetches each connection in parallel when the owner views a month, unless that
     month loaded in the last 5 minutes.
   - Idempotency keys are derived in code: `view:<connection>:<month>:<slot>`. An explicit
     Refresh uses the press's key.
   - Isolation: a failure is recorded per connection and never hides that connection's last good
     month, let alone another connection's. Each connection has a 20-second deadline; a fetch
     that outlives it keeps running in the background (a later view joins it) and the view says
     `pending` with the stored month. Each connection's events and calendars are read in their own
     error boundary and capped at 2,000 events per connection, so one busy or broken account
     cannot crowd out or fail another. The web app requests each account's month separately and
     shows each one as it answers.
   - A calendar missing from a complete listing (removed or unshared upstream) is marked
     unavailable and stops being listed or shown; it comes back, with the owner's choice, if the
     provider lists it again.

3. **Stored snapshots.** Months are stored rather than only proxied, so that meeting prep (run by
   the worker, which holds no tokens), auto-refresh and an offline view keep working. The app role
   still deletes nothing: a vanished event is flagged `removed`.

4. **One sign-in shape for both providers.** `SignInRequest` (label, kind, optional `login_hint`)
   is shared. Pending states and attempts are shared too (`auth/signins.py`). Each provider keeps
   its own loopback callback listener (Outlook on the redirect URI's port, Google on 8766), with
   the hardened callback of T22.
   - Microsoft: `prompt=select_account`.
   - Google: `prompt=consent select_account` with `access_type=offline` and PKCE.

5. **Least privilege.**
   - Microsoft: `Calendars.ReadBasic`, plus `Calendars.Read.Shared` only when shared mailboxes
     are configured.
   - Google: `openid email calendar.calendarlist.readonly calendar.events.readonly`.

   Neither provider can write. Google refresh tokens live in an encrypted `RefreshTokenVault`
   (memory only where the platform has no encryption). Disconnecting deletes the tokens; Google's
   refresh token can be revoked separately through the Google Account's third-party connections.

6. **Routes** move to `/calendar/...` (see `apps/api/calendar_routes.py`). Viewing a month uses
   the run budget. An explicit refresh uses the owner budget, like `POST /actions`, and answers
   with outcome codes only; the view reads the month back with `GET`, the one route that shows
   event text.

7. **Migration 0015** creates the four tables, carries connections and calendars over with their
   ids (so tokens already cached keep working), and drops the Phase 2 tables. It cannot be
   downgraded.

## Consequences

- Any month can be viewed. The first view of a month waits for the providers (bounded per request
  by timeouts and one retry).
- A provider outage or an expired sign-in shows as a per-account notice with a Reconnect button,
  and the other accounts render normally.
- Shared-mailbox calendars get a new id format and are listed again (off) after the upgrade.
- The desktop app has no sign-in command: connecting and reconnecting happen in the web app.
