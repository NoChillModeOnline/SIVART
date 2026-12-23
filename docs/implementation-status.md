# Implementation status

Status: capability table refreshed 2026-12-20 for the sweeper (#84), proposals (#83) and the Obsidian note adapter
(#90, #94); the verification tables below still date from 2026-11-10 to 2026-11-12 (PR #27). Phase plans: `phase-1-plan.md`,
`phase-2-plan.md`, `phase-3-plan.md`. This is a development-stage, single-owner, localhost system. It is not production-ready and nothing here
claims otherwise.

Vocabulary: **implemented** (code exists), **verified** (a test or live run passed, date given),
**configured-but-unverified**, **disconnected** (no credentials or no connector), **proposed** (designed, not in the
repo), **blocked** (must not be enabled yet), **deferred** (decided for later). "Implemented" never implies
"verified".

## Verified after the Phase 1 backend (2026-11-10)

| Check | Result |
|---|---|
| `make test` | **1132 passed, 1 skipped**, coverage 96.74% (run before a last small backend change); lint, typecheck and secrets exit 0 |
| `make typecheck` | clean |

The `make test` figures were reported by the backend session; cargo, lint, secrets and audit were not rerun for this
PR's later edits. **Not run locally:** `npm run e2e` (including `e2e/workflows.spec.ts`, which approves through the
Approvals page) because Docker/Postgres were unavailable; the SQL tests and e2e run only in CI. **Not run at all:**
a live desktop run; live Ollama; `pg_dump`/`pg_restore`. Web vitest, typecheck and build were rerun for
the review fixes (see the PR).

CI on the PR head `433276c` and on the merge commit `ece18c2` (2026-11-12): all 12 workflow jobs green, including
`integration` (Postgres), `e2e` and `desktop-cargo-audit` (`cargo audit`).

## Verified baseline before Phase 1 (2026-11-10, `db79cd1`)

| Check | Result |
|---|---|
| `make lint`, `make typecheck` (pyright strict 0 errors), `make secrets`, `make audit` | pass |
| `make test`, no database settings | 718 passed, 121 skipped (Postgres-backed tests) |
| `make test` with Postgres | **838 passed, 1 skipped** (the opt-in live eval), coverage 96.64% |
| Web: typecheck, unit tests, build | pass, 20 tests |
| Desktop: typecheck, tests | pass, 214 tests |
| `cargo test` (desktop) | 45 passed |
| `npm run e2e` | first run **failed** (stack exited early, cause not found; ran while cargo compiled); rerun **12 passed**. No e2e spec covers approvals. |
| `make evals` (`qwen3.5:latest`) | first run **failed** (ReadTimeout at 180 s, cold model load); rerun **passed** (benign 100% proposed; no-tool and hostile 0% proposed), 9m29s |

**Not run in this local baseline:** `cargo audit` and the GitHub CI workflow (CI runs both on every pull request;
see the section above). Two first-run failures were environmental and passed on rerun; the e2e cause is unknown, so
treat e2e as flaky until it passes repeatedly. Source: the plan's "Verification of this report"; re-run before
relying on it after any change. The edits in PR #27 to `apps/api/{actions,approvals,main}.py`,
`tests/unit/test_approvals_session.py` and everything under `packages/orchestrator` and `packages/verification` post-date
this baseline; the section above covers only `make test` and `make typecheck` for them.

## Capability table

| Area | Status | Evidence | Next approval requirement |
|---|---|---|---|
| Agent loop (free-form) | deferred | None. Runs give the model no tools (`docs/sivart-os.md`). Planner fills typed slots instead (plan 2.3). | Owner review of any loop that lets a model choose tools |
| Tools | implemented, verified (unit/security) | Registry and call validation `packages/tools/`; `notes.create` (`packages/tools/notes.py`), `obsidian.search/read/write` | Each new tool: risk tier, forbid extras, idempotency key, allow/deny/approval tests |
| External-effect tool + fake adapter (`fake.tasks.create`) | implemented as a **FAKE demo adapter**; tests pass | `packages/tools/fake_tasks.py` (`EXTERNAL_EFFECT`, writes a local `fake_tasks` row), mounted in the owner API registry only (`apps/api/main.py:142`); idempotent test `test_orchestrator.py:615`. Not a real task system | A real adapter needs its own design review (ADR 0005) |
| Policy engine, ActionGate, Executor | implemented, verified | `packages/policy/engine.py:52`, `gate.py:92,112,155`, `executor.py:67`; `tests/security/test_action_gate.py`, `test_executor.py` | Any change to fingerprint binding (provider, account, target) is a safety-boundary change: owner review |
| Approval state machine + DB trigger | implemented, verified (Postgres tests) | `approvals.py:14`, migration `0008` :43-72 | Same as above |
| Approval API (bearer) | implemented, verified | `apps/api/approvals.py` | n/a |
| Approval API (cookie session) | implemented in PR #27; unit tests pass | `apps/api/approvals.py`, `actions.py`, `main.py`; `tests/unit/test_approvals_session.py` (cookie, CSRF, forged, foreign Host, signed-out, budget). Before this PR the router was bearer-only. No live desktop run | Owner review of auth change; live desktop run |
| Approval GUI (web) | implemented in PR #27; web unit tests pass | `apps/web/src/pages/Approvals.tsx` (+ test, `lib/approvals.ts`); `nav.ts` adds an Approvals entry. `e2e/workflows.spec.ts` approves through this page; not run locally (no Docker/Postgres), green in CI's `e2e` job on `433276c` | Live desktop run |
| Work orders, signals, deterministic planner, receipts, verifier, manual reconciliation | implemented (unit/integration tests pass; not yet run against a live desktop) | `packages/orchestrator/{transitions,service,planner,intake,sql}.py`, `packages/verification/create_task.py`, migration `0011` (trigger mirrors the transition table), routes `apps/api/workorders.py`; tests `tests/unit/test_orchestrator.py`, `test_workorders_api.py`, `tests/integration/test_work_orders_postgres.py`. One type (`create_task`), one step. | Owner review of migration `0011`; live GUI run |
| Obsidian note work orders (`add note:`, first real adapter) | implemented; unit tests pass (`test_planner_note.py`, `test_create_note_verifier.py`, `test_note_orders.py` against a real temp vault, web and desktop label tests). Postgres: `tests/integration` all pass (173, 2026-12-20, including the `create_note` type test, `test_models_match_migrations` and the privilege tests). **Live check 2026-12-21** (scripted through the real app, dev database and the real vault; approval via the `/approvals` route, no browser click): completed with adapter `obsidian` and exact file content, replay refused, denied wrote nothing, a missing `Inbox` ends `needs_reconciliation` then `failed`. **Not run:** a browser-click GUI run (the desktop checks, `docs/phase-1-smoke-test.md` Check B, passed 2026-12-22) | `packages/orchestrator/planner.py`, `packages/verification/create_note.py`, migration `0017` (type check only; no new grant), `apps/api/main.py`. One step, fixed `Inbox/` folder, never overwrites. ADR 0009 is still proposed | Owner review of migration `0016`; a live smoke test with a real vault; mark ADR 0009 accepted |
| Sweeper / automatic recovery of stuck work orders | implemented; unit tests pass (`test_orchestrator.py` sweep tests, `test_expiry_sweep.py`) | `OrchestratorService.sweep_stuck` runs every 5 minutes from the API (`_sweep_work_orders`, `apps/api/main.py`) and calls `reconcile` on `ready`, `running`, `verifying` and `needs_reconciliation` orders. It reads back and never resends, and honours the 10 minute lease (`DEFAULT_RUNNING_LEASE`). Manual `POST /workorders/{id}/reconcile` still works. A handler is cut off after 2 minutes (`DEFAULT_HANDLER_TIMEOUT`, reason `handler_timeout`), well under the lease, and the order is then settled by read-back | n/a |
| Work-order dedupe | implemented, coarse | Same UTC day plus case-folded text, or explicit `dedupe_key` (`intake.py`; a reused key with different text is 409 `dedupe_conflict`) | Owner decides if too coarse |
| Runs and skills | implemented, verified | `packages/runs/`, `packages/skills/`; read-only skills `project-status`, `meeting-prep`, `status-note-drafter`, `project-briefing`; run states in `workflow-states.md` | A skill never executes an effect; it may only propose one (ADR 0009) |
| Sub-agents (child runs) | implemented, verified (unit/contract/Postgres) | ADR 0004; `project-briefing` declares `spawns` | GUI grouping of child runs |
| Proposals from runs | implemented; unit, contract and Postgres tests pass; not yet run against a live vault | ADR 0009; `packages/runs/proposals.py`, migration `0016` (trigger mirrors `TRANSITIONS`), `apps/api/proposals.py` | Owner review of migration `0016` and the approve route; GUI page |
| Worker | implemented, verified | `packages/runs/worker.py:32`; advisory lock `sql.py:24`; exit 3 if lock held | n/a |
| Scheduler | deferred | None; runs start only from the GUI (README) | Design review: scheduled runs must go through `RunService` |
| Memory | deferred | `packages/memory/` empty | Provenance memory, tombstone rows, owner-role purge script (plan conflict 4) |
| Model providers: Ollama (runs, `/propose`) | implemented; live eval verified; fallback models configured-but-unverified | `packages/runtime/ollama.py`, router `packages/runtime/router.py`, `OLLAMA_FALLBACK_MODELS` (commit `db79cd1`) | Rerun `make evals` after any model, prompt or tool-description change |
| Model providers: Anthropic (`/propose` only) | implemented; whether a key is set is unknown (`.env` was not read) | `packages/models/` | Key and cost limits |
| Model provider: Claude for runs | proposed | README: adapter not built | Needs `ANTHROPIC_API_KEY`; must not use a claude.ai login |
| Connectors: calendar (Outlook and Google, read-only), email, issues | calendar: unified month calendar (ADR 0007): Graph, Google, iCloud-via-Outlook and demo providers (mocked HTTP only), connections with confirmed email, reconnect and disconnect, `calendar.fetch_month`, loopback sign-in for both providers and encrypted-or-memory-only token stores built; run against one real work account and one Google account on 2026-12-22; email, issues proposed | `packages/calendar/`, `apps/api/calendar_*.py`; app credentials are the owner's | Personal Microsoft and Workspace accounts untested (docs/calendar-setup.md); every write via `ActionGate` |
| Connector: Discord bot | disconnected (stub) | `apps/discord_bot/main.py:13,21` exits without token; gateway not built | Token plus design review |
| GUI: Overview, Skills, Runs | implemented, verified (unit + e2e) | `apps/web/src/App.tsx`, `nav.ts` (HEAD) | n/a |
| GUI: Command, Workflows | implemented; web unit tests pass; e2e specs exist (`e2e/workflows.spec.ts`); not run locally (no Docker/Postgres), green in CI's `e2e` job on `433276c` | `apps/web/src/pages/Command.tsx`, `Workflows.tsx`; the API they call: `apps/api/workorders.py` | Live desktop run |
| GUI: Memory, Calendar, Integrations, Operations | Calendar and Integrations implemented | `nav.ts` marks Memory, Projects, Automations, Research, Content, Settings "deferred"; Calendar and Integrations have web routes. Operations has no entry. (The "9 surfaces" list is from the plan; this repo does not contain it, so the mapping is the plan's.) | One screen per phase, each with a spec |
| Desktop (Tauri) | implemented, verified (256 TS + 56 Rust tests); live approve, execute and deny passed 2026-12-22 (owner-reported); the DAG pane is derived from one run's status and the app says when no worker is running (verified with tests and a real-Postgres check of `/status`, not against a live desktop on Windows) | `docs/sivart-desktop.md` (section "Approvals sign-in fix and honesty pass (2026-11-10)": approvals-unavailable indicator, dead trust/bypass switch removed, "autonomy is UI only" label); `api.rs:84,169`. Those edits are in PR #27 and post-date the baseline | n/a |
| Voice (faster-whisper STT, Chatterbox/Windows TTS) | implemented; on-demand start/stop unverified | `packages/voice/`, `apps/api/voice.py` | n/a |
| Observability | implemented (redacting logs); OpenTelemetry off by default | `packages/observability/logging.py:52`; `tests/security/test_log_redaction.py` | n/a |
| Security controls | implemented, verified; gaps in `threat-model.md` | `apps/api/auth.py:36`, `ratelimit.py`, `session.py`; DB roles `tests/integration/test_db_privileges.py` | Process-local limits and replay state stay a known limit |
| Isolation for engineering execution | blocked | No sandbox; only fixed-argv `git` (`packages/skills/collector.py:90,111`) | Real boundary (e.g. no-network container, no credentials) before any unattended execution |
| Standing consent | deferred | Not built; external effects cannot be allowlisted (`engine.py:42`) | Phase 5 or later; never for high-risk classes |
| Budgets (steps, retries, daily cost) | proposed | Usage recorded, never enforced; only the last usage entry kept (`service.py:76-87`) | Owner sets limits |
| Outlook calendar, read-only, several accounts and calendars (Phase 2) | Implemented through slice 10 | Outlook integration, web Calendar, and meeting prep. See [Phase 2 report](phase-2-report.md). | Live smoke test passed 2026-12-22 (`calendar-setup.md`); R4 item 6 and the Linux file mode open |
| `external_read` risk tier | implemented (slice 2); one tool uses it, `calendar.fetch_month` | `packages/policy/engine.py` (`external_read_allowlist`), `packages/tools/registry.py`; wiring in `apps/api/main.py`; threat model T20, T21 | n/a |
| Meeting-prep brief | Implemented | `packages/skills/meeting_prep.py` reads stored events and emits a deterministic brief with source references | Open Calendar and select Prepare |
| Ops and CI | CI verified (2026-11-12: all 12 jobs green on PR #27's head `433276c` and on `main`); local checks verified | `.github/workflows/ci.yml` runs on pull requests and pushes to `main`, including `integration`, `e2e` and `desktop-cargo-audit`; `make` targets in `Makefile`; Postgres in Docker only | n/a |
| Backup and restore | implemented; restore drill run 2026-12-20/21 on the dev database (76 KiB dump, revision 0017, 17 tables matched); unit tests pass | `scripts/db_backup.py`, `scripts/db_restore_check.py`, `make backup`, `make restore-check`; see `recovery-runbook.md`. Restore over the live database stays manual | Repeat the drill after a schema change; back up `ENCRYPTION_MASTER_KEY` separately |

## Reading this table

- A `proposed` row means a design exists in the plan, not in the repo. Check `git status` and the paths before
  trusting any row.
- The Postgres-backed tests (`tests/integration`, many security tests) need `make services-up`; without it the suite
  skips them and a green run proves less.

## Known limits (moved from the README)

- Work orders: two types (`create_task`, `create_note`), each with one step. A background sweeper (every 5 minutes,
  PR #84) reconciles stranded orders and manual reconcile still works, both only after a 10 minute lease; the executor
  cuts a handler off after 2 minutes (`handler_timeout`). Duplicate detection is the same
  UTC day plus case-folded text, or an explicit `dedupe_key` (reused with different text: 409 `dedupe_conflict`).
  A work-order approval is spent only via `/workorders/{id}/execute`; `/approvals/{id}/execute` answers 409
  `work_order_approval`. The generic `/actions` route still exists for other approvals. One test hard-kills a real process
  between the note write and the receipt (`tests/integration/test_work_orders_kill.py`); the other crash tests simulate it.
- Single-use tracking of authorized actions is per process and in memory, so a second API process on the same database
  refuses to start (Postgres advisory lock `sivart-api`, reason `api_already_running`; `packages/core/advisory_lock.py`). It also refuses to start when it cannot reach the
  database to take the lock (`api_lock_unavailable`).
- Skills do not go through the approval gate yet: the one skill, `project-status`, is read-only and needs no
  approval. A skill that writes or sends must be wired to `ActionGate` before it is registered.
- The GUI has Approvals, Command and Workflows pages, unit-tested, plus `e2e/workflows.spec.ts`, which approves,
  denies, executes and cancels through them (CI runs it). Automations, memory, research, content and settings pages
  are not built; the sidebar marks them Deferred. There is no scheduler: runs start only from the GUI. The desktop's
  autonomy control is a UI label only.
- The model only writes a summary sentence and gets no tools. The Claude Agent SDK adapter is not built, so the
  hosted-model path for runs is absent (the `/propose` route still supports Anthropic).
- Cancelling a run stops the skill, but a `git` command already started is allowed to finish (20 second limit).
- The owner API uses one static token. Rate limiting and a failed-token lockout exist (per process). Browser sessions
  are a signed cookie derived from that token: rotating the token, signing out, or restarting the API ends every
  session.
