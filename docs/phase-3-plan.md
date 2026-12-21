# Phase 3 plan (draft, 2026-12-20): scheduler and the first approved remote write

Status: proposed. Nothing here is built. Phase 3 starts only after Phase 1 slices 1 to 6 and the Phase 2 smoke test
are done. Scope comes from `docs/adr/0006-outlook-calendar-read-only.md` ("Phase 3, the first approved external
write, will need provider and account in the approval fingerprint") and `docs/sivart-os.md` ("Scheduler: Phase 3").
Each part below needs its own ADR before code.

Goal: SIVART can start runs on a schedule, and can perform one approved write to a remote provider, with the
approval bound to the provider and account and the result confirmed by a read-back.

## Part A: Scheduler

Rules from the repo: scheduled runs go through `RunService` only (`docs/implementation-status.md`); only the worker
executes skills; a scheduled run can never carry an effect, only propose one (ADR 0009 proposal sink).

| # | Slice | First failing test |
|---|---|---|
| A1 | ADR: schedule model (cron-like or fixed intervals), time zone and daylight-saving rules, missed-run policy (skip, never backfill by default), owner pause and emergency stop | n/a (decision doc) |
| A2 | Migration and store: `schedules` table, `sivart_app` gets no DELETE or TRUNCATE; denied statements in `tests/integration/test_db_privileges.py` | A schedule row cannot be deleted by `sivart_app` |
| A3 | Scheduler loop in the worker process (advisory lock already ensures one worker): enqueues a normal queued run, idempotent per (schedule, fire time) | A restart mid-tick fires a given slot once |
| A4 | Owner routes (`OwnerAccess.guard`, budget, CSRF) to create, pause and list schedules; route sweep test updated | 401 without credentials, 429 at budget |
| A5 | GUI: Automations page (web, desktop) with next-run, last-run and pause | Spec for the new screen |

First schedule to ship: `meeting-prep` or `project-status`, both read-only.

## Part B: First approved remote write

Recommendation: create a calendar event on one provider and account. It is visible to others, so it proves the
approval fingerprint (provider, account, target, content hash), credential handling for a write scope, and remote
read-back. The owner may prefer a lower-blast-radius target; see questions.

| # | Slice | First failing test |
|---|---|---|
| B1 | ADR: write scope (`Calendars.ReadWrite` for Graph, or the Google equivalent), consent impact, what the approval card shows, rollback (delete the event) | n/a |
| B2 | Fingerprint change: approval binds provider, account and target. This is a safety-boundary change: owner review of `packages/policy` | An approval for account A is refused for account B |
| B3 | New tool and handler: `external_effect`, idempotency key, no allowlist, forbidden extras; event text is untrusted | Allow, deny and approval paths; replay writes nothing |
| B4 | Verifier: re-reads the event from the provider by a path separate from the handler's return value; unknown outcome reconciles by read-back, never resends | A handler that lies, and one that writes then raises |
| B5 | Work-order type and planner rule (closed enum; code picks tool, account and risk) | Hostile text cannot change account or tool |
| B6 | Opt-in live test on the owner's machine, never in CI | Owner records result |

Calendar code today is read-only by design (no write call exists). Adding one is a rule change in `CLAUDE.md`
(the Calendar paragraph) and in `docs/threat-model.md`, which must be updated in the same PR.

## Owner decisions needed first

1. Which remote write first: calendar event, a hosted task, or something else? (Recommend a calendar event on the
   owner's own test account.)
2. Which provider first: Microsoft or Google?
3. Scheduler: is a missed run skipped or caught up once? (Recommend skipped.)
4. Is a budget (steps, retries, daily cost) required before scheduled runs? Budgets are proposed, not built.

## Not in Phase 3

Standing consent or allowlisting any external effect, email or message send, unattended engineering execution (no
sandbox exists), free-form agent loops, memory.

## Exit criteria

The four gates pass with the report saying what ran; the owner records the live write and one scheduled run;
`docs/implementation-status.md`, `docs/threat-model.md` and `docs/recovery-runbook.md` are updated.
