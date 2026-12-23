# Calendar setup: Outlook and Google

SIVART shows meetings, appointments and other events from any mix of Microsoft and Google accounts
in one read-only month calendar (**Calendar** in the web app). This page covers the provider setup,
the environment variables and local testing. For the design, see
[ADR 0007](adr/0007-unified-calendar-by-month.md); for the security controls, see
[threat-model.md](threat-model.md) (T21–T25).

SIVART only ever reads a calendar. It requests read scopes only, the providers have no write call,
and every month fetch runs through `ActionGate` and `Executor` as the `external_read` tool
`calendar.fetch_month`.

## Supported accounts and permissions

| Provider | Account types | API | Delegated permissions (scopes) |
| --- | --- | --- | --- |
| Microsoft | Work or school (Microsoft Entra ID) and personal (Outlook.com, Hotmail, Live) | Microsoft Graph v1.0 `calendars` and `calendarView` | `Calendars.ReadBasic` (MSAL adds `openid`, `profile`, `offline_access`) |
| Google | Gmail and Google Workspace | Google Calendar API v3 `calendarList` and `events` | `openid`, `email`, `calendar.calendarlist.readonly`, `calendar.events.readonly` |

These are the minimum permissions for the feature, checked against the providers' documentation
in November 2026:

- **`Calendars.ReadBasic`** reads events except their body, attachments and extensions. It covers
  title, times, location and `onlineMeeting.joinUrl` (the Teams link). It needs no admin consent
  and works with personal accounts.
- **`calendar.calendarlist.readonly`** lists the calendars the account is subscribed to.
- **`calendar.events.readonly`** reads those calendars' events. Invitations appear because they
  are events on the invitee's own calendar. The narrower `calendar.events.owned.readonly` would
  hide subscribed and shared calendars.
- **`email`** (Google) and the ID token's `preferred_username` (Microsoft) give the confirmed
  address shown next to each account. It is used only for display and as a sign-in hint; it never
  identifies the account.
- **`Calendars.Read.Shared`** is added only if you set `OUTLOOK_SHARED_MAILBOXES` (Exchange
  shared calendars). See `.env.example`.

## How accounts are identified and isolated

Each connection is stored under its provider and stable account id:

- Microsoft: MSAL's home account id (`<object id>.<tenant id>`).
- Google: a UUID derived from the OpenID `sub`.

Signing in again to the same account reconnects it and refreshes its email. A different account
becomes a new connection. Connections are never merged: an event's identity is (connection,
calendar, provider event id).

SIVART has one owner. Every calendar route requires the owner's token or session (`OwnerAccess`),
so each connection belongs to the owner who authorized it.

If one connection's sign-in expires or its provider is down, it shows its own notice and keeps its
last loaded events. The other connections are fetched and shown as usual.

## Microsoft Entra app registration

1. Open the [Microsoft Entra admin center](https://entra.microsoft.com) and go to **App
   registrations → New registration**.
2. Under **Supported account types**, choose **Accounts in any organizational directory and
   personal Microsoft accounts**. For one organization only, paste its **Directory (tenant) ID**
   too (under "App registered for one organization only?" on the page), or set `OUTLOOK_AUTHORITY`.
3. Under **Redirect URI**, choose the platform **Public client/native (mobile & desktop)** and
   enter `http://127.0.0.1:8765/integrations/outlook/callback`. Use `127.0.0.1`, not `localhost`.
4. Under **API permissions**, add **Microsoft Graph → Delegated → `Calendars.ReadBasic`**. Some
   organizations require admin approval anyway; a sign-in then ends as *permission needed* until an
   admin grants it.
5. Create **no client secret**. SIVART is a public client using the auth-code flow with PKCE.
6. Copy the **Application (client) ID** into `.env` as `OUTLOOK_CLIENT_ID`.

## Google Cloud OAuth client

1. In the [Google Cloud console](https://console.cloud.google.com), pick a project and enable the
   **Google Calendar API** (**APIs & Services → Library**).
2. Under **Google Auth Platform**, configure the consent screen:
   - **Audience:** **External**, so both Gmail and Workspace accounts can sign in. (Internal
     admits only your own Workspace organization.)
   - **Data access:** add `openid`, `.../auth/userinfo.email`,
     `.../auth/calendar.calendarlist.readonly` and `.../auth/calendar.events.readonly`. Google
     treats the calendar scopes as *sensitive*.
   - While the app is in **Testing**, add every account you will connect under **Test users**.
     In Testing mode Google expires refresh tokens after 7 days, so the account shows
     *Sign-in expired* and needs **Reconnect**. Publish the app for long-lived use. Until it is
     verified, Google shows an "unverified app" screen.
3. Under **Clients → Create client**, choose **Desktop app**. Desktop clients accept any loopback
   port, so there is no redirect URI to register. SIVART uses
   `http://127.0.0.1:8766/integrations/google/callback`.
4. Put the client ID and secret in `GOOGLE_CALENDAR_CLIENT_ID` and
   `GOOGLE_CALENDAR_CLIENT_SECRET`. Google does not treat a desktop client's secret as
   confidential, but SIVART still keeps it out of source code and logs. Store it in `.env`
   (git-ignored) or a secrets store.
5. **Workspace accounts:** an admin can block third-party apps under **Admin console → Security →
   API controls**. If a Workspace sign-in is refused, ask the admin to trust the client ID.

## Environment variables

| Variable | Needed for | Meaning |
| --- | --- | --- |
| `OUTLOOK_CLIENT_ID` | Outlook | Entra Application (client) ID. An id, not a secret. |
| `OUTLOOK_AUTHORITY` | — | Defaults to `https://login.microsoftonline.com/common`. |
| `OUTLOOK_REDIRECT_URI` | — | Defaults to `http://127.0.0.1:8765/integrations/outlook/callback`. |
| `OUTLOOK_TOKEN_CACHE_DIR` | — | Folder for the encrypted token stores of both providers. Defaults to a per-user folder outside the repo. |
| `GOOGLE_CALENDAR_CLIENT_ID` | Google | Desktop OAuth client ID. |
| `GOOGLE_CALENDAR_CLIENT_SECRET` | Google | Desktop OAuth client secret. |
| `OUTLOOK_SHARED_MAILBOXES` | — | Exchange shared calendars (work or school accounts only). |
| `ICLOUD_OUTLOOK_STORE_ID` | — | iCloud via classic Outlook on Windows (see [calendar-staging.md](calendar-staging.md)). |
| `CALENDAR_AUTO_REFRESH_MINUTES` | — | `0` turns it off; otherwise this month and next refresh on this interval (minimum 5). |
| `DEMO_CALENDAR_ENABLED` | — | `true` allows clearly labelled sample accounts, for trying the app without real accounts. |

Run `make migrate` before starting the API. Migration 0015 builds the calendar tables and carries
existing accounts over.

## Tokens

- Microsoft tokens are kept in MSAL's cache. Google refresh tokens are kept in
  `google-calendar.tokens`. Both are encrypted with `msal-extensions` (DPAPI, Keychain or
  libsecret) in the token folder, outside the repo and every approved root.
- Where the platform offers no encryption, tokens stay in memory only. There is no plaintext
  fallback. Integrations says which applies.
- Tokens never reach the database, a log or an API response.
- **Disconnect** deletes that connection's local tokens and hides its events. To revoke SIVART's
  Google access at the provider, remove it from your Google Account's third-party connections.

## Entering the ids in the page instead of `.env`

After you register the app (the two sections above), open **Integrations**. Each provider's card
walks the registration and has a form for what it gives back: the Application (client) ID for
Outlook, the Client ID and Client secret for Google. **Save and continue** turns sign-in on at
once, with no restart.

- They are kept encrypted on this computer (the card says so), or in memory only where the platform
  cannot encrypt: then enter them again after a restart.
- `.env` always wins. A provider set up there shows "Set in .env" and cannot be changed from the
  page. Saved ids can be removed (**Remove**) once no account uses them.
- A single-tenant Entra app needs its Directory (tenant) ID in the page's optional field (or
  `OUTLOOK_AUTHORITY` in `.env`, which wins).
- Design and limits: [ADR 0008](adr/0008-sign-in-app-ids-from-the-page.md), threat T26.

## Using it

1. Open **Integrations** and use **Connect Outlook account** or **Connect Google account**. Name
   the connection, and optionally give an email to preselect the account. The provider's account
   chooser always appears, so you can pick a different account or add a second one from the same
   provider.
2. Finish signing in, in the browser tab on the PC running SIVART. The callback answers only on
   `127.0.0.1`.
3. Open **Calendar**. Each month loads from every connection. The page shows:
   - a month grid, with filters by account and by calendar;
   - for the selected day, each event's title, start and end in your time zone, location, a
     **Join meeting** link when there is one, and its source account, provider, email and
     calendar.
4. Under **Integrations → Calendars**, turn on any secondary or shared calendar. Only the default
   calendar starts on.
5. An account that shows **Sign-in expired** or **Permission needed** gets a **Reconnect** button.
   It signs in again with that account's email as the hint.

Recurring series arrive as occurrences: Graph `calendarView`, and Google `singleEvents=true`.
Edited occurrences appear at their new time, and cancelled ones are left out. All-day events keep
their dates (the end date is exclusive) and are not shifted by time zone. Results are paged with
Graph `@odata.nextLink` (followed only on Graph's host) and Google `nextPageToken`, up to 50 pages.

## Local testing without live accounts

```powershell
uv run pytest tests/unit/test_calendar_routes.py tests/unit/test_calendar_fetch.py tests/unit/test_calendar_service.py tests/contract/test_calendar_store_contract.py
```

```powershell
cd apps/web; npm test; npm run e2e
```

The tests use a fake MSAL, a mocked Google OAuth server, mocked Graph and Google Calendar APIs, and
scripted providers. They cover:

- one Outlook and one Google account showing events together;
- a second account from either provider;
- disconnecting one account while the others keep working;
- expired sign-in and provider outages, each isolated to its account;
- reconnecting with the email hint;
- recurrence, all-day events, pagination, meeting links and https-only links.

`npm run e2e` drives two demo accounts through the real API (`DEMO_CALENDAR_ENABLED=true` on the
throwaway stack).

### Live smoke test (2026-12-22, owner's Windows PC)

One Microsoft work account and one Google account.

| Check | Result |
|---|---|
| Both accounts fetch | pass |
| Disconnecting Google leaves Outlook's events unchanged | pass |
| Reconnect Google through the loopback callback | pass; the same connection was revived |
| Google consent, app in Testing | "unverified app" warning, then calendar permission checkboxes |
| Token files (`calendar-clients.tokens`, `google-calendar.tokens`, `token_cache.bin`) | DPAPI-encrypted, no readable token text |
| Prepare (`meeting-prep`) | `succeeded`; both accounts in the brief |

Two faults found and fixed first: a token file written by an elevated process was unreadable to the normal API
(PR #115), and a stray character after `OUTLOOK_REDIRECT_URI` in `.env` left Outlook off with no visible error.

Not observed: Microsoft's consent screens (the account was signed in earlier), and everything below.

### Still needs live testing

These cannot be proven with mocks:

- Entra consent for a real work, school and personal Microsoft account.
- A Google Workspace account whose admin restricts third-party apps.
- `onlineMeeting.joinUrl` on personal Microsoft accounts, where Graph may leave it empty.
- Google's 7-day refresh-token expiry in Testing mode, followed by Reconnect.
- The `login_hint` prefill on both providers' real sign-in pages.
- An invitation from another organizer appearing on the invitee's calendar, on each provider.
- A real recurring series with one edited and one cancelled occurrence, on each provider.
