# Phase 1 plan (updated 2026-12-20): work orders end to end

Status: draft for owner review. Supersedes the Phase 1 rows scattered across `docs/implementation-status.md`
(dated 2026-11-12) and `docs/sivart-os.md`. Nothing here is built by this document.

Goal: a signal becomes a work order that is planned by code, approved by the owner, executed once through
`ActionGate` and `Executor`, verified by a read-back, and settled automatically if it strands. Proven with one real
(local) adapter, not only the fake one.

## Done since the last status doc

| Item | Where |
|---|---|
| Phase 1 backend, approvals over session cookie, fake adapter | PR #27 |
| Approval and idempotency gap fixes, reconcile ordering | #30, #37 |
| Background sweeper for stranded work orders (every 5 min, reads back, never resends) | #84 |
| Proposals from runs (ADR 0009 proposal sink) | #83 |
| Desktop work-order view | #88 |
| First real adapter chosen and planned: Obsidian `add note:` (`docs/adr/0010-first-real-work-order-adapter.md`, `docs/work-order-note-adapter-plan.md`) | #85, #89 |
| Obsidian note adapter code and e2e spec | #90, merged as #94 |
| Duplicate migration 0016 fixed (note migration is now 0017), cargo advisories patched, e2e made hermetic, `make secrets` made portable | #98 |
| Full checks run on 2026-12-20: `make test` with Postgres 2032 passed, e2e 27/27, `make evals` pass, web 128 and desktop 368 tests, cargo 77 tests | #98 |

The adapter ADR is now `0010-first-real-work-order-adapter.md`; `0009-proposal-sink.md` keeps 0009 (slice 6).

## Remaining slices, in order

| # | Slice | Done when | Needs owner |
|---|---|---|---|
| 1 | **Done (#94).** Land the Obsidian note adapter (PR #94). Its branch also carries a duplicate sweeper commit that is already in `main`; resolve that, rerun the four gates and the Postgres and e2e suites | Merged; `add note:` completes with `adapter: obsidian` against a temp vault in CI | Merge (Travis merges) |
| 2 | **Run 2026-12-21, scripted (no GUI click), passed** (`docs/phase-1-smoke-test.md`). Live smoke test of the note path: real vault, `Inbox/` created once, real approval click in the web and desktop apps | Order `completed`, one file in `Inbox/`, receipt `obsidian`; a second execute writes nothing | Run it; record the result |
| 3 | **Still open: Check B, owner runs it** (the desktop cannot be driven from the automation session). Live run of the approvals cookie path against a real API from the desktop on Windows | Approve and deny work from the desktop; result recorded in `docs/sivart-desktop.md` | Run it |
| 4 | **Done (#100).** Executor handler timeout (2 minutes), under the 10 minute running lease (`DEFAULT_RUNNING_LEASE`) | A hung handler ends `needs_reconciliation` and reconciles by read-back; test with a handler that never returns | Review of the executor change |
| 5 | **Done (#101):** a second API process is refused (advisory lock). Process-safety of single-use tracking (was per process, in memory) | Either persisted in Postgres or the "run one API process" limit is enforced by a startup lock and documented | Choose: persist or enforce |
| 6 | **Done; ADR 0010 accepted 2026-12-21.** Doc repair: fix the sweeper contradiction between the capability table and "Known limits", mark ADR 0009 accepted once reviewed, renumber the duplicate ADR 0009, refresh `implementation-status.md` | Grep shows no doc claiming nothing sweeps stuck orders; one ADR per number | Mark ADR accepted |
| 7 | **Done (#103).** Ops baseline: a tested backup and restore (`pg_dump`/`pg_restore`) script, then a restore drill | Script in `scripts/`, drill result in `docs/recovery-runbook.md` | Run the drill |
| 8 | **Done (#102).** Real kill test: SIGKILL the API between write and receipt (the current crash tests only simulate it) | Reconcile completes with exactly one file | None |

## Owner decisions still open

1. Dedupe is "same UTC day plus case-folded text" or an explicit `dedupe_key`. Keep, or tighten? (Recommend keep
   until a real duplicate is seen.)
2. Slice 5: persist single-use tracking, or keep one process and enforce it? (Recommend enforce: simpler.)
3. Multi-step orders stay out of Phase 1; they need their own ADR (ADR 0010 says so).

## Not in Phase 1

More work-order types, multi-step orders, editing or deleting notes, append mode, any remote write.

## Exit criteria

The four gates pass (`make lint && make typecheck && make test && make secrets`), plus web and desktop suites and
`npm run e2e`, with the report stating which actually ran. The live smoke tests (slices 2 and 3) are recorded by the
owner.
