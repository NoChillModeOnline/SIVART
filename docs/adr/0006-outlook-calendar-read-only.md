# 0006. Outlook calendar, read-only (Phase 2)

Status: proposed, 2026-11-13. Not accepted until the owner answers the questions at the end. Builds on 0005. This ADR
proposes two changes to the safety boundary (a new risk tier and one route that cannot use the session cookie); both
need the owner's review before any code is written.

## Context

Phase 1 proved the path from request to verified effect with a fake adapter (ADR 0005). Phase 2 connects the first
real provider, read-only: show real upcoming events and build a sourced meeting-prep brief. This is the first time the
application holds a real credential and the first time untrusted text from outside (event subjects, locations,
attendee names, bodies) enters the system. Nothing in Phase 2 writes to a calendar.

Facts below marked (MS) were read on learn.microsoft.com on 2026-11-13. Anything not marked is a design choice.

## Decision

### Provider and data flow

- `packages/integrations/outlook/` holds a `CalendarProvider` protocol, a Graph implementation and a
  `FakeCalendarProvider`, split into a reader and a fetcher like `packages/tools/fake_tasks.py`.
- A sync fetches events and stores them in local tables. The GUI and skills read only those tables; nothing but the
  sync touches the network.
- The Graph call is `GET /me/calendarView` with `startDateTime` and `endDateTime`. It returns occurrences, exceptions
  and single instances, so the server expands recurring events (MS, `graph/api/user-list-calendarview`).
- Times come back in UTC unless a `Prefer: outlook.timezone` header is sent (MS). Store the UTC instant plus the
  event's original time zone name; show times in the owner's local zone; keep all-day events as dates.
- Paging: follow `@odata.nextLink` until it is absent, using the whole URL and never extracting the skip token. A
  page can hold zero or more results, and default and maximum page sizes differ per API (MS, `graph/paging`). The
  default page size for `calendarView` is not stated there, so the code must not assume one. Only follow a next link
  whose host is `graph.microsoft.com`.
- Throttling: a throttled call gets HTTP 429 with `Retry-After`; wait that long and do not retry immediately (MS,
  `graph/throttling`). The Outlook limits are 10,000 requests per 10 minutes and four concurrent requests per app ID
  and mailbox (MS, `graph/throttling-limits`). The sync makes requests one at a time and retries at most twice per
  sync. A sync that still fails ends as `rate_limited` with the wait time, not as an empty calendar.

### Policy and audit

- A sync runs as a registered tool through `ActionGate` and `Executor`, so each one is audited and no code calls a
  handler directly. The tool is mounted in the owner API's registry only, never in the proposer's registry.
- Proposed change: a fourth risk tier, `external_read`. It is allowed only for tools on an explicit allowlist and never
  needs approval. Today's `read` tier means local reads (`PolicyEngine.evaluate` allows it without a list), so reusing
  it would let any future network read through unreviewed. `external_effect` stays never allowlistable.
  **This changes `packages/policy/engine.py` and `packages/tools/registry.py`; it is flagged for owner review.**

### Sign-in and tokens

- Authorization-code flow in the system browser as a public client: no client secret. MSAL Python provides the two
  halves (`initiate_auth_code_flow`, `acquire_token_by_auth_code_flow`), generates `state` if none is given, and
  validates the response (MS, MSAL Python reference). The reference does not describe PKCE for these two methods. It
  does say `acquire_token_interactive` provides PKCE and uses an `http://localhost` redirect (MS, "Acquire tokens").
  Open item 2 below decides which to use.
- The redirect URI is registered exactly under "Mobile and desktop applications". Microsoft recommends `127.0.0.1`
  over `localhost`, ignores the port when matching a localhost redirect, and does not accept an `http://127.0.0.1`
  URI in the portal's text box: it has to be added in the app manifest (MS, `entra/identity-platform/reply-url`).
- Tokens are never stored in Postgres, `.env`, logs, API responses or the browser. A public client can persist the
  cache in a file, with file locking if anything else can open it (MS, MSAL Python token cache page). Microsoft's
  Python reference calls plain-file persistence unencrypted and points to MSAL Extensions for encrypted persistence;
  Windows protection for the Python extension is open item 3. Until it is settled, the cache file lives in a
  per-user directory outside the repository with owner-only permissions, and nothing is persisted if the platform
  offers no protection.
- Proposed route exception: the sign-in callback cannot carry the session cookie (the redirect comes from the identity
  provider), so it is guarded by a single-use, short-lived `state` created by an owner-guarded start route. Every
  other Phase 2 route uses `owner_guard` and the shared limiters. **This is the one owner route that does not use
  `owner_guard`; it is flagged for owner review.**

### Permissions

- Request `Calendars.ReadBasic`, delegated. Per the Graph pages it is the least-privileged permission for
  `calendarView` for work, school and personal accounts, needs no admin consent, and leaves out properties "such as
  body, attachments, and extensions". The permissions page was read through a summary, so confirm the exact wording
  in the Entra portal at registration time.
- Event bodies are the main prompt-injection surface, so they stay out unless the owner chooses `Calendars.Read`.

### Data (migration 0012)

- `integration_accounts`, `calendar_events`, `calendar_syncs`. Each event row has provider, account id, provider event
  id, source link, fetch time and a removed flag. No DELETE or TRUNCATE for `sivart_app`; events that disappear at the
  provider are marked removed. Denied statements go into `tests/integration/test_db_privileges.py`, tables into
  `migrations/env.py` for the drift test.
- A sync's result is a row: started, finished, fetched count, outcome code. Outcome codes only, never upstream error
  text.

### Untrusted content

- Subject, location, attendee names and body text are held in a frozen `UntrustedText` type. The gate, approval-card
  builders and tool-argument models do not accept it. A test builds a hostile event (instructions in every field) and
  asserts it cannot reach a tool call, an approval card or a policy decision.
- The GUI renders these fields as text nodes only.

### Meeting-prep brief

- A read-only `meeting-prep` skill in `packages/skills`, registered with a `SkillManifest` and run by the worker like
  `project-status`. It reads only the local tables.
- Sections: purpose, participants, agenda, commitments, open questions, follow-up. Every line cites its source (event
  id and source link); a section with no source says so instead of guessing. With `Calendars.ReadBasic` there is no
  agenda text, so that section says "no agenda text is available at this permission level".
- Model text reaches a run only through the existing summary path, with no tools, and only when a local model is
  configured. A run without a model produces the deterministic brief alone.

### States the GUI must show

`disconnected` (no credentials, with setup steps), `connected`, `syncing`, `stale` (last good sync older than a
threshold), `rate_limited`, `expired` (sign-in needed again), `error` (outcome code). Missing credentials produce
`disconnected`, never sample data. Fake-provider data carries a visible demo label.

### Not in Phase 2

Any write to a calendar, email, Google Calendar, a scheduler, delta sync or change notifications, the Today page.

## Consequences

- Phase 2 adds one dependency (`msal`) and one migration. `make audit` runs after the lockfile changes.
- Until the real-account smoke test runs on the owner's machine, "connected" is verified only against mocked HTTP and
  the fake provider. Status docs must say so.
- Phase 3 (the first approved external write) will need provider and account in the approval fingerprint; this ADR
  does not change the fingerprint.

## Open items (not confirmed from Microsoft Learn on 2026-11-13)

1. Default and maximum page size for `calendarView`.
2. Whether `initiate_auth_code_flow` / `acquire_token_by_auth_code_flow` apply PKCE for a public client. If not,
   use `acquire_token_interactive` (PKCE documented) and drop the custom callback route, which also removes the
   `owner_guard` exception above.
3. How the Python MSAL Extensions package protects a persisted cache on Windows. Microsoft documents DPAPI for the
   Node extensions only.
4. The Outlook limits above come from a section summary and a Learn search excerpt, not a full-page read.

## Questions for the owner

1. Work or school tenant, or a personal Microsoft account? This sets the authority (`organizations`, `consumers`,
   `common` or a tenant id). The code reads it from one setting.
2. Register the Entra app yourself (name, redirect URI, delegated `Calendars.ReadBasic`). The ADR does not need a
   client id until the smoke test.
3. Approve adding `msal`, or choose a hand-written OAuth client on `httpx`? Recommended: `msal`, because Microsoft
   says to use its library for token acquisition rather than your own logic.
4. Approve the new `external_read` tier?
5. Approve the one callback-route exception, or wait for open item 2 to see whether it is needed?
6. Brief: deterministic only, or may it use the local Ollama model for summary text?
