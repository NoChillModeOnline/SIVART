# Phase 2 plan: first live read-only workflow (Outlook calendar)

Status (updated 2026-12-20): slices 1 to 10 are built; later PRs added Google sign-in, sign-in app ids entered in
Integrations, a tenant id field, a month view across providers (ADR 0007) and a desktop calendar. The owner's live
smoke test remains open. See [Phase 2 report](phase-2-report.md) and the "Remaining work" section below.
Follows `docs/adr/0006-outlook-calendar-read-only.md`.

## Remaining work (updated 2026-12-20)

| # | Item | Done when | Needs owner |
|---|---|---|---|
| R1 | Register the Entra app (and a Google Cloud OAuth client) per `docs/calendar-setup.md` | Client ids entered in Integrations | Do it |
| R2 | Live smoke test with two real accounts of different kinds | Recorded: consent behavior, account isolation, token-cache encryption, loopback callback, sync and Prepare | Run it |
| R3 | Verify encrypted token persistence on Windows (DPAPI via `msal-extensions`) and the POSIX file mode on Linux | Result in `docs/calendar-setup.md` and ADR 0006 open item 3 | Run it |
| R4 | Close ADR 0006 open items 5 and 6 (listing calendars under `Calendars.ReadBasic`; how consent blocks surface) | Answered against a real tenant | Part of R2 |
| R5 | Decide the data purge: owner-run script with the migration role, or hidden-and-marked-removed is enough | ADR 0006 question 3 answered; script added if yes | Decide |
| R6 | Optional improvements, only if R2 shows a need: delta sync, cross-account duplicate matching, a shared throttle budget | Each needs its own ADR | Decide after R2 |

Everything else in Phase 2 is verified only against mocked HTTP and demo providers. Calendar stays read-only; writes
belong to [Phase 3](phase-3-plan.md).

Goal (from the build prompt): connect one calendar provider read-only, show real upcoming events, generate a sourced
meeting-prep brief, and label any remaining fixture data.

Rules for every slice: failing test first (CLAUDE.md), one commit per slice, and the four gates before a slice is
called done: `make lint && make typecheck && make test && make secrets`. Web changes also run `npm run typecheck`,
`npm test`, `npm run build`, `npm run e2e`. Slice reports say which gates actually ran.

## Slices, in build order

| # | Slice | First failing test | Files (new unless noted) |
|---|---|---|---|
| 1 | Contracts and fake provider: `CalendarEvent`, `CalendarAccount`, `SyncOutcome`, `CalendarProvider`, `UntrustedText`, `FakeCalendarProvider` | A hostile event cannot be passed to `ToolCall` arguments or an approval-card builder (type refuses it) | `packages/integrations/outlook/{models,provider,fake,untrusted}.py`, `tests/unit/test_calendar_models.py` |
| 2 | `external_read` tier and allowlist | `PolicyEngine` allows an allowlisted `external_read` tool, denies an unlisted one, still requires approval for `external_effect`, refuses to allowlist `external_effect` | `packages/tools/registry.py`, `packages/policy/engine.py` (changed; owner review), `tests/unit/test_policy_external_read.py` |
| 3 | Migration 0012 and store (accounts, calendars, events, syncs) | `sivart_app` cannot DELETE or TRUNCATE the new tables, including `integration_accounts` and `calendars`; events of two accounts with the same provider event id are stored as two rows; `test_models_match_migrations` passes | `migrations/versions/0012_calendar.py`, table module, `migrations/env.py` and `tests/integration/test_db_privileges.py` (changed), `tests/integration/test_calendar_store.py` |
| 4 | Graph provider against mocked HTTP (`respx`) | Recurring series arrive as occurrences; a 429 with `Retry-After` is waited out once then ends `rate_limited`; a next link to another host is refused | `packages/integrations/outlook/graph.py`, `tests/unit/test_graph_provider.py` |
| 5 | Sync tool and handler through gate and executor | A sync is audited, runs once per request, and an unreadable store ends `inconclusive`, not success | `packages/integrations/outlook/sync.py`, `apps/api/main.py` (changed), `tests/unit/test_calendar_sync.py` |
| 6 | Sign-in, tokens and states, for several accounts | Two accounts of different kinds (work and personal) keep separate tokens, and signing one out leaves the other connected; missing credentials give `disconnected` with setup text and no events; an expired token gives `expired`; a tenant that blocks user consent gives `consent_required`; the cache file is never written inside the repo | `packages/integrations/outlook/auth.py`, `apps/api/integrations.py`, `tests/unit/test_outlook_auth.py`, `tests/unit/test_outlook_callback.py`, `tests/security/test_token_handling.py`, `tests/security/test_outlook_callback_http.py` (built in two parts: 6a core, 6b routes and the loopback callback listener; DPAPI and Keychain unverified here) |
| 7 | API routes: list, add and remove accounts, enable calendars, events, sync | Each route refuses a cookie write without the CSRF header, a foreign Host and a foreign Origin, and answers 429 when the budget is spent | `apps/api/calendar_routes.py` (built; routes under `/integrations/calendar`), `apps/api/main.py` (changed), `tests/unit/test_calendar_routes.py`, `tests/integration/test_calendar_routes_postgres.py` |
| 8 | `meeting-prep` skill (deterministic, takes an account and calendar filter) | Hostile calendar text stays out of JSON, Markdown, events and logs. Each event cites its account, calendar and reference. A section with no source says so. The worker makes no model request. | `packages/skills/meeting_prep.py`, registry entry, `tests/unit/test_meeting_prep.py` |
| 9 | Web: Integrations (account list, Add account) and Calendar (account badge, account filter) pages, demo label | Disconnected state shows setup steps and no events; events of two accounts render separately and every event has its account badge; event text containing markup renders as text; stale state is labelled; one failing account does not hide the others | `apps/web/src/pages/{Integrations,Calendar}.tsx`, `src/lib/{types,api,reasons}.ts` and `nav.ts` (changed), vitest files, `apps/web/e2e/calendar.spec.ts` |
| 10 | Docs | Doc paths and symbols exist (grep) | `docs/implementation-status.md`, `docs/threat-model.md` (new rows T20 onward), `docs/recovery-runbook.md`, `docs/workflow-states.md` if touched |

**Integrations page (built, own PR, 2026-11-17):** `apps/web/src/pages/Integrations.tsx` (`#/integrations`: add an account through Microsoft's sign-in in a new tab, only for `https://login.microsoftonline.com/`; list, sync, remove, calendar switches, demo accounts) with `apps/web/e2e/integrations.spec.ts`, and the same screen in the desktop app (`apps/desktop/src/components/IntegrationsDialog.tsx`, which cannot add a Microsoft account: it shows the web address to copy). `GET /integrations/calendar/accounts` gained `demo_accounts_enabled`. The web Calendar page is delivered in slice 9b.

**Order change (owner, 2026-11-17):** after slice 7 the Integrations page (account list, Add account, remove, sync status, demo label; the account half of slice 9) is built before slice 8, then slice 8, then the Calendar page, then slice 10.

Slices 1 to 5 need no credentials and no network. The real-account smoke test (slice 6 and 9 against a real Outlook
account) is opt-in, marked `@pytest.mark.live`, never in CI, and run by the owner on their machine.

## Acceptance tests (from the build prompt's `required_tests`, Phase 2 items)

| Requirement | Test |
|---|---|
| Missing credentials and provider disconnection | Slices 6 and 9: `disconnected` state, setup guidance, zero events, no sample data |
| Calendar time zones and recurring events | Slice 4: events in several zones, an all-day event, a series with an exception, daylight-saving boundary |
| Pagination, rate limits, expired credentials, stale data | Slices 4, 6, 9 |
| Prompt injection in documents and event text | Slices 1 and 8: hostile subject, location, attendee name and body; asserts no tool call, no approval card, no policy change |
| Never show "synced" without evidence | Slice 9: the status line is built from the last `calendar_syncs` row; with no row it says "never synced" |
| Fixtures labelled and separate from live data | Slice 9: fake-provider events render with a demo badge; a test fails if a demo event renders without it |
| Several accounts, never merged | Slices 3, 6, 9: two fake accounts with the same meeting; it appears twice, each with its own badge; removing one account hides only its events |
| GUI journey | Slice 9 e2e: open Integrations (disconnected), connect two fake-provider accounts, see events from both, press Prepare, read a sourced brief that cites account and calendar |

## Checkpoints

1. Owner answers the ADR questions and approves the ADR and this plan.
2. After slice 2 (policy change): owner reviews `engine.py` and `registry.py` before slice 3.
3. After slice 6: owner registers the Entra app and runs the opt-in smoke test.
4. After slice 10: phase report (changed files, tests actually run, evidence, known limits, next approval needed).

## Known limits to state in the phase report

Delta sync is not built (each sync re-reads a window). Tokens persist per user, per machine, in one cache file for all
accounts. The same meeting in two accounts is shown twice (no cross-account matching). Stored events cannot be erased by
the application, only hidden and marked removed. The brief is deterministic and has no agenda text at
`Calendars.ReadBasic`. Throttling is handled by waiting, not by a shared budget across processes.
