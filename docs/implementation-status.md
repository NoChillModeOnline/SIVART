# Implementation status

Status: 2026-11-10, worktree `ollama-model-roles` at `db79cd1` plus uncommitted working-tree edits (Phase 1 backend,
approvals cookie auth, web Approvals page, desktop honesty pass). This is a development-stage, single-owner, localhost system. It is not production-ready and nothing here
claims otherwise.

Vocabulary: **implemented** (code exists), **verified** (a test or live run passed, date given),
**configured-but-unverified**, **disconnected** (no credentials or no connector), **proposed** (designed, not in the
repo), **blocked** (must not be enabled yet), **deferred** (decided for later). "Implemented" never implies
"verified".

## Verified after the Phase 1 backend (working tree, 2026-11-10)

| Check | Result |
|---|---|
| `make test` | **1132 passed, 1 skipped**, coverage 96.74% (run before a last small backend change); lint, typecheck and secrets exit 0 |
| `make typecheck` | clean |

Reported by the backend session; web, desktop, cargo, e2e, lint, secrets and audit were **not** rerun after the
backend, Approvals page or desktop edits. **Not run at all:** `cargo audit`; CI on GitHub. Web vitest 41 and e2e 18 (including Command and Workflows) are reported by the web agent and not re-verified. The Command and Workflows
pages were still being written when this was updated.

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

**Not run:** `cargo audit`; the GitHub CI workflow (`.github/workflows/ci.yml` has never run on GitHub, README
Current limitations). Two first-run failures were environmental and passed on rerun; the e2e cause is unknown, so
treat e2e as flaky until it passes repeatedly. Source: the plan's "Verification of this report"; re-run before
relying on it after any change. The working-tree edits to `apps/api/{actions,approvals,main}.py`,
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
| Approval API (cookie session) | implemented in working tree, uncommitted; unit tests pass | `apps/api/approvals.py`, `actions.py`, `main.py` diffs; `tests/unit/test_approvals_session.py` (cookie, CSRF, forged, foreign Host, signed-out, budget). At HEAD the router is bearer-only. No e2e spec, no live desktop run | Commit; owner review of auth change; e2e spec |
| Approval GUI (web) | in working tree, uncommitted | `apps/web/src/pages/Approvals.tsx` (+ test, `lib/approvals.ts`); `nav.ts` diff adds an Approvals entry. Not covered by the baseline; no e2e spec for approvals | Run web typecheck/test/build/e2e, then commit |
| Work orders, signals, deterministic planner, receipts, verifier, manual reconciliation | implemented (unit/integration tests pass; not yet run against a live desktop) | `packages/orchestrator/{transitions,service,planner,intake,sql}.py`, `packages/verification/create_task.py`, migration `0011` (trigger mirrors the transition table), routes `apps/api/workorders.py`; tests `tests/unit/test_orchestrator.py`, `test_workorders_api.py`, `tests/integration/test_work_orders_postgres.py`. One type (`create_task`), one step. Uncommitted | Owner review of migration `0011` and the working tree, then commit; live GUI run |
| Sweeper / automatic recovery of stuck work orders | not built | Nothing moves stuck orders automatically; `POST /workorders/{id}/reconcile` is a manual call, allowed for `running`, `ready` and `verifying` only after the 10 minute lease (`DEFAULT_RUNNING_LEASE`, `service.reconcile`). The executor has no handler timeout, so the lease is not tied to one | Design review; a handler timeout |
| Work-order dedupe | implemented, coarse | Same UTC day plus case-folded text, or explicit `dedupe_key` (`intake.py`; a reused key with different text is 409 `dedupe_conflict`) | Owner decides if too coarse |
| Runs and skills | implemented, verified | `packages/runs/`, `packages/skills/`; one read-only skill `project-status`; run states in `workflow-states.md` | A skill with an external effect needs design review and `ActionGate` wiring |
| Sub-agents (child runs) | implemented, verified (unit/contract/Postgres); unused | ADR 0004; no skill declares `spawns` | Approval-gated proposals from a sub-agent are deferred |
| Worker | implemented, verified | `packages/runs/worker.py:32`; advisory lock `sql.py:24`; exit 3 if lock held | n/a |
| Scheduler | deferred | None; runs start only from the GUI (README) | Design review: scheduled runs must go through `RunService` |
| Memory | deferred | `packages/memory/` empty | Provenance memory, tombstone rows, owner-role purge script (plan conflict 4) |
| Model providers: Ollama (runs, `/propose`) | implemented; live eval verified; fallback models configured-but-unverified | `packages/runtime/ollama.py`, router `packages/runtime/router.py`, `OLLAMA_FALLBACK_MODELS` (commit `db79cd1`) | Rerun `make evals` after any model, prompt or tool-description change |
| Model providers: Anthropic (`/propose` only) | implemented; whether a key is set is unknown (`.env` was not read) | `packages/models/` | Key and cost limits |
| Model provider: Claude for runs | proposed | README: adapter not built | Needs `ANTHROPIC_API_KEY`; must not use a claude.ai login |
| Connectors: calendar (Outlook, read-only), email, issues | disconnected / proposed | `packages/integrations/` empty; no app credentials | Own app registration and OAuth; read-only first; every write via `ActionGate` |
| Connector: Discord bot | disconnected (stub) | `apps/discord_bot/main.py:13,21` exits without token; gateway not built | Token plus design review |
| GUI: Overview, Skills, Runs | implemented, verified (unit + e2e) | `apps/web/src/App.tsx`, `nav.ts` (HEAD) | n/a |
| GUI: Command, Workflows | implemented; web vitest 41 and e2e 18 passing, as reported by the web agent (not re-run by this doc's author) | The API they call: `apps/api/workorders.py`; I did not read the page code | Re-verify, then live desktop run |
| GUI: Memory, Calendar, Integrations, Operations | proposed / deferred | `nav.ts` marks Memory, Projects, Automations, Research, Content, Settings "deferred"; Calendar, Integrations and Operations have no entry. (The "9 surfaces" list is from the plan; this repo does not contain it, so the mapping is the plan's.) | One screen per phase, each with a spec |
| Desktop (Tauri) | implemented, verified (214 TS + 45 Rust tests at the baseline); live approvals path unverified | `docs/sivart-desktop.md` (section "Approvals sign-in fix and honesty pass (2026-11-10)": approvals-unavailable indicator, dead trust/bypass switch removed, "autonomy is UI only" label); `api.rs:84,169`. Those edits are in the working tree and post-date the baseline | Confirm `/approvals` works with the cookie against a live API once the auth change is committed |
| Voice (faster-whisper STT, Chatterbox/Windows TTS) | implemented; on-demand start/stop unverified | `packages/voice/`, `apps/api/voice.py` | n/a |
| Observability | implemented (redacting logs); OpenTelemetry off by default | `packages/observability/logging.py:52`; `tests/security/test_log_redaction.py` | n/a |
| Security controls | implemented, verified; gaps in `threat-model.md` | `apps/api/auth.py:36`, `ratelimit.py`, `session.py`; DB roles `tests/integration/test_db_privileges.py` | Process-local limits and replay state stay a known limit |
| Isolation for engineering execution | blocked | No sandbox; only fixed-argv `git` (`packages/skills/collector.py:90,111`) | Real boundary (e.g. no-network container, no credentials) before any unattended execution |
| Standing consent | deferred | Not built; external effects cannot be allowlisted (`engine.py:42`) | Phase 5 or later; never for high-risk classes |
| Budgets (steps, retries, daily cost) | proposed | Usage recorded, never enforced; only the last usage entry kept (`service.py:76-87`) | Owner sets limits |
| Ops and CI | CI configured-but-unverified; local checks verified | `.github/workflows/ci.yml` never run on GitHub; `make` targets in `Makefile`; Postgres in Docker only | Push and observe a green CI run; run `cargo audit` |
| Backup and restore | proposed (manual) | No script in the repo; see `recovery-runbook.md` | Test a restore before relying on it |

## Reading this table

- A `proposed` row means a design exists in the plan, not in the repo. Check `git status` and the paths before
  trusting any row; another session is editing the tree.
- The Postgres-backed tests (`tests/integration`, many security tests) need `make services-up`; without it the suite
  skips them and a green run proves less.
