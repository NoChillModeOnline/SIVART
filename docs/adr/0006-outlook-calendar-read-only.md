# 0006. Outlook calendar, read-only, several accounts (Phase 2)

> Partly superseded by [ADR 0007](0007-unified-calendar-by-month.md): connections replace accounts, months are
> fetched on demand instead of a fixed sync window, and routes moved to `/calendar`. The read-only, loopback
> sign-in and token decisions below still apply.

Status: proposed, revised 2026-11-14 with the owner's answers. Not accepted until the questions at the end are
answered. Builds on 0005. This ADR proposes two changes to the safety boundary (a new risk tier, approved in
principle by the owner, and one route that cannot use the session cookie); both are reviewed by the owner before
they merge.

## Context

Phase 1 proved the path from request to verified effect with a fake adapter (ADR 0005). Phase 2 connects the first
real provider, read-only: show real upcoming events and build a sourced meeting-prep brief. This is the first time the
application holds a real credential and the first time untrusted text from outside (event subjects, locations,
attendee names, bodies) enters the system. Nothing in Phase 2 writes to a calendar.

The owner wants several Outlook accounts connected at once, mixing work, school and personal accounts, each with its
own calendars. Phase 2 is designed for that from the start, because one account per install would make the data
model, the token cache and the GUI wrong later.

Facts below marked (MS) were read on learn.microsoft.com on 2026-11-13. Anything not marked is a design choice.

## Owner decisions (2026-11-14)

- Add `msal` for sign-in and token handling.
- Add the `external_read` risk tier.
- The meeting-prep brief is deterministic only; no model text.
- Several accounts of any kind, and several calendars per account.

## Decision

### Provider and data flow

- `packages/integrations/outlook/` holds a `CalendarProvider` protocol, a Graph implementation and a
  `FakeCalendarProvider`, split into a reader and a fetcher like `packages/tools/fake_tasks.py`.
- A sync fetches events for one account and stores them in local tables. The GUI and skills read only those tables;
  nothing but the sync touches the network.
- The Graph call is `calendarView` with `startDateTime` and `endDateTime`. It returns occurrences, exceptions and
  single instances, so the server expands recurring events (MS, `graph/api/user-list-calendarview`). `GET
  /me/calendarView` reads the default calendar only; each other calendar is read by its own calendarView call, so
  the sync loops over the account's enabled calendars. Whether `Calendars.ReadBasic` also covers listing an
  account's calendars is open item 5.
- Times come back in UTC unless a `Prefer: outlook.timezone` header is sent (MS). Store the UTC instant plus the
  event's original time zone name; show times in the owner's local zone; keep all-day events as dates.
- Paging: follow `@odata.nextLink` until it is absent, using the whole URL and never extracting the skip token. A
  page can hold zero or more results, and default and maximum page sizes differ per API (MS, `graph/paging`). The
  default page size for `calendarView` is not stated there, so the code must not assume one. Only follow a next link
  whose host is `graph.microsoft.com`.
- Throttling: a throttled call gets HTTP 429 with `Retry-After`; wait that long and do not retry immediately (MS,
  `graph/throttling`). The Outlook limits are 10,000 requests per 10 minutes and four concurrent requests per app ID
  and mailbox (MS, `graph/throttling-limits`). The limit is per mailbox, so accounts do not share a budget, but a
  sync still makes requests one at a time and waits out a throttled call once (the merged provider retries a 429
  once, `MAX_RETRIES = 1`). A sync that still fails ends as `rate_limited`
  with the wait time, not as an empty calendar.

### Several accounts and calendars

- One app registration that accepts work, school and personal accounts, signing in with authority `common` (MS,
  MSAL Python overview: `common` signs in both work and personal Microsoft accounts). Every account uses the same
  client id and redirect URI.
- MSAL keeps several accounts in one token cache: `get_accounts` lists them and a token is requested for one
  chosen account (MS, MSAL Python "Acquire tokens"). Each account is a row in `integration_accounts` holding
  provider, a label, the MSAL account identifier, tenant kind (work, school or personal, as reported at sign-in) and
  status. Tokens never go in that row.
- A `calendars` table lists each account's calendars with an enabled flag. The owner chooses which calendars sync.
- Events are never merged across accounts. Each event keeps its account id, calendar id and provider event id, and
  the GUI shows an account badge on every event. The same meeting invited to two of the owner's mailboxes appears
  twice. No cross-account matching is attempted in Phase 2.
- One account failing never hides the others: each account has its own state and its own last sync row.
- Removing an account signs it out (its tokens leave the cache) and marks it `disconnected`. Its stored events are
  marked removed and hidden, not erased, because `sivart_app` has no DELETE (CLAUDE.md). The build prompt also asks
  for deletion and export of stored records; this gap is stated in the known limits and is question 3 below.

### Policy and audit

- A sync runs as a registered tool through `ActionGate` and `Executor`, so each one is audited and no code calls a
  handler directly. The tool is mounted in the owner API's registry only, never in the proposer's registry. The
  tool's only argument is the account id, so the audit fingerprint (a hash of the tool name and arguments)
  identifies the account, and the `calendar_syncs` row carries the account id and the request's idempotency key.
  No audit row, log, error body or sync report carries a token or event text, and no response does except the two
  owner-only GETs described under "Untrusted content". (The audit log has no account field; adding one
  would be a policy-layer change, and the owner chose the fingerprint link instead for Phase 2.)
- New risk tier `external_read` (approved in principle). It is allowed only for tools on an explicit allowlist and
  never needs approval. Today's `read` tier means local reads (`PolicyEngine.evaluate` allows it without a list), so
  reusing it would let any future network read through unreviewed. `external_effect` stays never allowlistable.
  **This changes `packages/policy/engine.py` and `packages/tools/registry.py`; the owner reviews that diff before it
  merges.**

### Sign-in and tokens

- Authorization-code flow in the system browser as a public client: no client secret. MSAL Python provides the two
  halves (`initiate_auth_code_flow`, `acquire_token_by_auth_code_flow`), generates `state` if none is given, and
  validates the response (MS, MSAL Python reference). The reference does not describe PKCE for these two methods, so
  slice 6 checked it: the tests run the real library against a stand-in for Microsoft and confirm the request carries
  an S256 challenge, that the verifier sent later matches it, and that no client secret is sent. **Decision (open item
  2): use the two-step flow.** `acquire_token_interactive` blocks a thread until the owner finishes, forces an
  `http://localhost` redirect and opens a listener of its own. Adding an account is one run of this flow.
- The redirect URI is registered exactly under "Mobile and desktop applications". Microsoft recommends `127.0.0.1`
  over `localhost`, ignores the port when matching a localhost redirect, and does not accept an `http://127.0.0.1`
  URI in the portal's text box: it has to be added in the app manifest (MS, `entra/identity-platform/reply-url`).
- Tokens are never stored in Postgres, `.env`, logs, API responses or the browser. A public client can persist the
  cache in a file, with file locking if anything else can open it (MS, MSAL Python token cache page). Microsoft's
  Python reference calls plain-file persistence unencrypted and points to MSAL Extensions for encrypted persistence;
  Windows protection for the Python extension is open item 3. **Decision: the cache is persisted only through
  `msal-extensions`' encrypted persistence** (Windows DPAPI, macOS Keychain; the owner chose this over a plain file),
  in a per-user directory outside the repository and every approved root, and **nothing is persisted if the platform
  offers no protection**: the cache then stays in memory and sign-in is repeated after a restart. There is no
  plaintext fallback. The DPAPI and Keychain behaviour cannot be exercised in the Linux build environment, so it is
  verified only on the owner's machine. One file holds every account, so losing it means signing in again, not losing
  data.
- The sign-in callback cannot carry the session cookie (the redirect comes from the identity provider), so it is
  guarded by a single-use, short-lived `state` created by an owner-guarded start route. **Decision (question 2,
  approved by the owner): it is not a route on the owner API at all.** It is served by its own tiny listener, bound
  to `127.0.0.1` only (port 8765 by default, the port in `OUTLOOK_REDIRECT_URI`), that serves one path, answers two
  fixed pages, reflects nothing, writes no access line and is not instrumented. Every route on the owner API,
  including the ones that start a sign-in and show its state, uses `OwnerAccess.guard` and the shared limiters, so the
  owner API has no public route and the route sweep test is unchanged. The listener has its own per-client failure
  limit. See `docs/threat-model.md` T22 (listener) and T23 (token cache).

### Permissions

- Request `Calendars.ReadBasic`, delegated, for every account. Per the Graph pages it is the least-privileged
  permission for `calendarView` for work, school and personal accounts, needs no admin consent, and leaves out
  properties "such as body, attachments, and extensions". The permissions page was read through a summary, so
  confirm the exact wording in the Entra portal at registration time.
- **Shared calendars (opt-in).** Exchange Online calendars shared with the owner are read through
  `GET /users/{mailbox}/calendars` and `/users/{mailbox}/calendars/{id}/calendarView`, which need delegated
  `Calendars.Read.Shared` (there is no ReadBasic variant). It is requested only when `OUTLOOK_SHARED_MAILBOXES`
  names mailboxes; the default scope is unchanged. The owner picks mailboxes in settings, not through a request, and
  each is validated to a plain SMTP address. Shared calendars arrive disabled, named `Name (mailbox)`. Work and
  school accounts only. Unverified against a real tenant; see `docs/threat-model.md` T25.
- A work or school tenant can still restrict which apps users may consent to. That account ends as
  `consent_required` with guidance to ask the tenant admin; it does not block the other accounts.
- Event bodies are the main prompt-injection surface, so they stay out unless the owner chooses `Calendars.Read`.

### Data (migration 0012)

- `integration_accounts`, `calendars`, `calendar_events`, `calendar_syncs`. Each event row has account id, calendar
  id, provider event id, source link, fetch time and a removed flag. A sync row has account id, started, finished,
  fetched count and an outcome code. Outcome codes only, never upstream error text.
- No DELETE or TRUNCATE for `sivart_app`. Events that disappear at the provider, and events of a removed account, are
  marked removed. Denied statements go into `tests/integration/test_db_privileges.py`, tables into
  `migrations/env.py` for the drift test.

### Untrusted content

- Subject, location, attendee names and body text are held in a frozen `UntrustedText` type. The gate, approval-card
  builders and tool-argument models do not accept it. A test builds a hostile event (instructions in every field) and
  asserts it cannot reach a tool call, an approval card or a policy decision.
- The GUI renders these fields as text nodes only. Account labels are owner-typed and rendered the same way.
- **Amendment (slice 7, approved by the owner):** the owner needs to see subjects, so exactly two owner-only GET
  responses carry event and calendar text: `GET /integrations/calendar/events` (subject and location) and
  `GET /integrations/calendar/accounts/{id}/calendars` (calendar name), each cut to 500 characters. Organizer,
  attendees and body are never returned. Text is revealed only by two view functions in
  `apps/api/calendar_routes.py`, onto plain `str` fields of response models used by those GETs and no others. It
  never appears in a log, an audit row, an error body, a non-GET response, a sync report, a tool argument or an
  approval card, and the responses carry `Cache-Control: no-store`. Threat model T24.

### Meeting-prep brief (deterministic)

- A read-only `meeting-prep` skill in `packages/skills`, registered with a `SkillManifest` and run by the worker like
  `project-status`. It reads only the local tables and takes an account and calendar filter.
- Sections: purpose, participants, agenda, commitments, open questions, follow-up. Every line cites its source
  (account, calendar and a digest of the provider event ID); a section with no source says so instead of guessing. With
  `Calendars.ReadBasic` there is no agenda text, so that section says "no agenda text is available at this
  permission level".
- No model text. The brief is built by code from stored events. A future decision to add a model summary would need
  its own review, because event text would then reach a prompt.

### States the GUI must show

Per account: `disconnected` (no credentials, with setup steps), `connected`, `syncing`, `stale` (last good sync older
than a threshold), `rate_limited`, `expired` (sign-in needed again), `consent_required`, `error` (outcome code).
Missing credentials produce `disconnected`, never sample data. Fake-provider data carries a visible demo label.

### Not in Phase 2

Any write to a calendar, email, Google Calendar, a scheduler, delta sync or change notifications, the Today page,
matching the same meeting across accounts.

## Consequences

- Phase 2 adds one dependency (`msal`) and two migrations: 0012 (the calendar tables) and 0013 (an idempotency key
  on `calendar_syncs`, so a sync runs once per request). `make audit` runs after the lockfile changes.
- Until the real-account smoke test runs on the owner's machine, "connected" is verified only against mocked HTTP and
  the fake provider. Status docs must say so. The smoke test should use at least two accounts of different kinds.
- Known limits: stored events cannot be erased by the application (hidden and marked removed only); one token cache
  file per machine; no cross-account matching; no delta sync.
- Phase 3 (the first approved external write) will need provider and account in the approval fingerprint; this ADR
  does not change the fingerprint.

## Open items (not confirmed from Microsoft Learn)

1. Default and maximum page size for `calendarView`.
2. **Resolved (slice 6):** `initiate_auth_code_flow` / `acquire_token_by_auth_code_flow` apply PKCE S256 for a
   public client, confirmed by tests against the real library. The two-step flow is used and the callback runs on its
   own loopback listener.
3. How the Python MSAL Extensions package protects a persisted cache on Windows. Microsoft documents DPAPI for the
   Node extensions only. **Open, verified only on the owner's machine:** the code persists only through
   `msal-extensions`' encrypted persistence and keeps the cache in memory where there is none, but DPAPI and Keychain
   cannot run in the Linux build environment. **Windows resolved (2026-12-22):** the files on the owner's PC are DPAPI
   blobs with no readable token text. Keychain, libsecret and the POSIX file mode remain unverified.
4. The Outlook limits above come from a section summary and a Learn search excerpt, not a full-page read.
5. Whether `Calendars.ReadBasic` allows listing an account's calendars (`GET /me/calendars`), which the multi-calendar
   design needs. **Resolved for a work account (2026-12-22):** the owner's account lists three calendars and fetches
   them. Personal and school accounts are untested.
6. How a tenant's user-consent policy surfaces to a public client at sign-in, so `consent_required` can be detected
   reliably rather than guessed from a generic error. **Partly resolved:** a fixed set of documented codes (65001,
   90094, 90093, 900941, 650056) and the `consent_required` error name are treated as consent blocks, whether they come
   back on the redirect or from the token endpoint, and a first-sign-in block is recorded as a sign-in attempt because
   no account exists to carry a status. **Still open:** whether Microsoft redirects back with an error at all or stops
   on one of its own pages (which would look like an abandoned sign-in); that needs a real tenant. The 2026-12-22 smoke
   test met no consent block, so this stays open.

## Questions for the owner

1. Will you register the Entra app yourself (name, "any organizational directory and personal Microsoft accounts",
   the loopback redirect URI, delegated `Calendars.ReadBasic`)? The ADR needs no client id until the smoke test.
2. Approve the one callback-route exception, or wait for open item 2 to see whether it is needed?
   **Answered: approved, as a loopback-only listener on its own port with no route on the owner API (see above).**
3. Stored events cannot be erased by the application. Is "hidden and marked removed" enough, or do you want a
   separate owner-run purge script (run with the migration role, outside the app) added to the plan?
   **Answered (2026-12-22): add the script.** `scripts/calendar_purge.py` (`make calendar-purge`) erases the rows of
   disconnected accounts as the owner role; `sivart_app` still has no DELETE.
