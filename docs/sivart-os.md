# SIVART OS: GUI, skills, runs

A local-first command center on top of SIVART's approval core. The GUI starts and watches **skill runs**;
a separate **worker** executes them; everything is recorded in Postgres and the files a run produces are
hashed. Nothing here can act outside this machine.

## Status

| Area | Implemented and verified | Disconnected / not configured | Deferred |
|---|---|---|---|
| GUI shell, Overview, Skills, Runs, live activity panel | Yes. Automated: 12 Playwright tests in real Chrome (phone width, themes, sign-out, CSP, a full run) | | Projects, Automations, Memory, Research, Content, Settings pages |
| `project-status` skill (read-only) | Yes. Ran on this repository end to end | | Other starter skills |
| Run lifecycle: queued, running, succeeded, failed, cancelling, cancelled | Yes (unit, contract and Postgres tests, live run) | `awaiting_approval` exists in the schema but nothing sets it | Approval-gated skills |
| Sub-agents: a skill starts specialist skills as child runs (ADR 0004) | Core: child runs, limits, cancel cascade (unit, contract and Postgres tests). `project-briefing` spawns `project-status` and `status-note-drafter` | | GUI grouping |
| Proposals: a run parks approval-gated tool calls for the owner (ADR 0009) | `ProposalSink`, `run_proposals` table and trigger, `/proposals` owner routes (unit, contract and Postgres tests). `status-note-drafter` proposes one `obsidian.write` | Needs `OBSIDIAN_VAULT` and `ENCRYPTION_MASTER_KEY`; without them the draft is still the result, with a reason | GUI for proposals (API only today) |
| Worker, restart recovery, cancel, emergency stop | Yes | | Killing a `git` child mid-run |
| Browser sessions (cookie, Host, CSRF) | Yes | | Multi-user accounts |
| Local model (Ollama) | Streaming covered by mocked tests only: no model is installed here | `OLLAMA_MODEL` unset: runs use the first chat model Ollama has installed (reason `ollama_detected`), else the no-model fallback; `/propose` still needs `OLLAMA_MODEL` | Claude Agent SDK adapter (needs `ANTHROPIC_API_KEY`) |
| Phase 1: work orders (signal, plan, approval, execute, receipt, verify, manual reconcile), `/signals` and `/workorders` routes | Backend implemented; unit and Postgres integration tests pass (`make test` 1132 passed, 1 skipped, 96.74% coverage, before a last small backend change). Not yet run against a live GUI/desktop. In PR #27 | Only a FAKE adapter (`fake.tasks.create`); no real connector | More types and steps. (`blocked` is not resumed by design: the planner refused the signal, so the owner submits a new one.) |
| Web Approvals page; cookie auth on `/approvals`, `/actions`, `/workorders` | Implemented in PR #27, unit-tested. Command and Workflows pages implemented; `e2e/workflows.spec.ts` (which approves through the Approvals page) was not run locally (no Docker/Postgres), CI runs it | | |
| Scheduler | | | Phase 3 |
| Memory / Obsidian search | | | Phase 2 |
| Voice, Codex, connectors | | | Phase 4 |

## How a run flows

1. The GUI calls `POST /runs` (cookie session plus `X-SIVART-CSRF`). The API validates the input against the
   skill's input model and stores a `queued` run pinned to the skill's **manifest hash**.
2. The worker claims the oldest queued run (`FOR UPDATE SKIP LOCKED`, one at a time) and calls
   `RunService.execute`. If the registered manifest no longer matches the pinned hash the run fails with
   `manifest_changed`.
3. The skill gathers facts with code, not a model: `resolve_within` confines the path to `REPO_ROOTS`, then the
   collector runs fixed-argument `git` commands. The model (if any) writes only a short summary, given the facts as
   quoted data and **no tools**. Without a model a deterministic summary is used and the run says so.
4. The service writes `report.md` and `report.json` under `ARTIFACT_ROOT/<run id>/`, records each file's SHA-256, and
   emits events. Events are written before the run turns terminal, so a stream never ends early.
5. `GET /runs/{id}/events` streams events as SSE. A reconnect resumes after `Last-Event-ID`.
   `GET /artifacts/{id}` re-checks the hash before serving and returns `409` if the file changed.

**Is a worker running?** Only the worker moves a run out of `queued`, so with none started a run waits for ever.
`GET /status` therefore carries `worker`: `running`, `absent` or `unknown`. It is a read-only look at the Postgres
advisory lock the one worker holds (`RunStore.worker_lock_held`, a `pg_locks` query that never takes the lock, so a
worker that is starting cannot lose it to the check), reused for 5 seconds so a polling GUI stays cheap. A check
that fails (no database, an error) is `unknown`, never `absent`: "absent" tells the owner to start a worker, which
is wrong advice when the truth is only "unsure". The desktop and web apps show a banner or chip from it.

## Sub-agents

A skill can hand work to specialist skills (`ctx.spawn(skill_id, input)`). Each becomes a **child run** with its own
row (`parent_run_id`), events and artifacts, started and awaited inline by `RunService`, because the one worker is
busy with the parent. What may spawn is decided by code: the parent's manifest lists the skills it may start
(`spawns`, part of the manifest hash), children cannot spawn, a parent starts at most 4, and a skill that needs
approval cannot be a child. The parent's events show `child_started` and `child_finished`; a failed or cancelled
child raises `ChildRunFailed` (handle it to degrade, or the parent fails with `child_failed`). Cancelling or timing
out a parent ends its running child as `cancelled`. See `docs/adr/0004-sub-agents.md`.

## Proposals

A run can ask for an effect only by proposing it (`ctx.propose(tool, arguments)`), and only for a tool its manifest
lists in `proposes`. The `ProposalSink` validates the call against the gate's registry, accepts only
`external_effect` tools, derives the idempotency key in code and stores the arguments encrypted in `run_proposals`.
A proposal is `held` until the top-level run succeeds, then `proposed`; a run that fails, is cancelled, times out or
is orphaned withdraws its tree's held proposals. The owner lists them with `GET /proposals` and decides with
`POST /proposals/{id}/approve` or `/reject`. Approving submits the call to `ActionGate`, which parks an ordinary
approval request, and records the owner's approval on it; nothing runs until the owner calls
`POST /approvals/{id}/execute`. Proposals expire after 7 days. See `docs/adr/0009-proposal-sink.md`.

`status-note-drafter` reads a repository, drafts a note (the model writes only the quoted summary) and proposes one
`obsidian.write` create named `SIVART status - <repo> - <date>.md` at the top of the vault. `project-briefing` runs
`project-status` and `status-note-drafter` as child runs and says whether a note waits for approval.

## Work orders (Phase 1 backend)

Routes (all owner-guarded, bearer or session cookie with CSRF on writes; `apps/api/workorders.py`): `POST /signals`
(201 new, 200 duplicate), `GET /workorders` (`status`, `limit` up to 100), `GET /workorders/{id}`,
`POST /workorders/{id}/execute`, `/cancel`, `/reconcile`. Approving goes through the existing
`POST /approvals/{id}/approve`; `execute` then runs the approved step once and verifies it. They share the GUI
request budget (240 a minute). The router receives the orchestration service only, built in `apps/api/main.py`
(`_mount_owner_api`); the model has no part in it: the planner is code (`packages/orchestrator/planner.py`).

- States and transitions: `workflow-states.md` section 3 (table copied from `packages/orchestrator/transitions.py`,
  mirrored by a trigger in migration 0011).
- Tables: `signals`, `work_orders`, `work_order_steps`, `work_order_events` (append-only), `receipts`,
  `verification_results`, `fake_tasks` (demo only). `sivart_app` can update only a work order's lifecycle columns and
  delete nothing (`tests/integration/test_db_privileges.py`).
- Reason codes shown by the API: `unsupported_request`, `empty_title`, `title_too_long`, `empty_signal`,
  `signal_too_long`, `dedupe_key_too_long`, `dedupe_conflict`, `work_order_approval` (from
  `POST /approvals/{id}/execute`), `approval_consumed`, `returned_before_run`, `gate_error`, `approval_denied`, `approval_expired`, `approval_pending`,
  `approval_spent`, `not_awaiting_approval`, `unknown_approval`, `unknown_work_order`, `unknown_verifier`,
  `not_cancellable`, `not_reconcilable`, `too_recent`, `conflict`, `interrupted`, `reconciling`,
  `cancelled_by_owner`, `cancelled_after_effect`, `task_missing`, `title_mismatch`, `verified`.
- **`add task:` uses a fake adapter.** `fake.tasks.create` is an external-effect tool by tier, so it always needs approval,
  but it only writes a row to a local table. It is registered in the owner API only, not in the `/propose` registry.
- **`add note:` is the first real adapter** (ADR 0010, `docs/work-order-note-adapter-plan.md`). With `OBSIDIAN_VAULT` set,
  `add note: <title> | <body>` (the body is optional and goes in as written) becomes a `create_note` order with one
  `obsidian.write` step in `create` mode. Code, never the text, picks the file: `Inbox/<date>-<slug>-<id>.md`. **Create the
  `Inbox` folder in the vault once**; the handler never creates folders, so without it the order ends `failed`
  (`note_missing`). Without a vault the signal is `blocked` (`vault_not_configured`). The order completes only after the
  verifier reads the file back (`packages/verification/create_note.py`, through `resolve_within`, comparing a SHA-256) and the
  receipt says `adapter: obsidian`. A different note already at the path is never overwritten: the order ends `failed`
  (`note_mismatch`). Reason codes added: `vault_not_configured`, `body_too_long`, `note_missing`, `note_mismatch`.
- Signal text is capped at 2000 characters after normalization (422 `signal_too_long`; a coarse 8000 bound applies
  before). A reused `dedupe_key` with different text is 409 `dedupe_conflict`. Reconcile works on `running`, `ready`
  and `verifying` only after a 10 minute lease (else 409 `too_recent`). A work-order approval cannot be spent via
  `POST /approvals/{id}/execute` (409 `work_order_approval`).
- Limits: two types (`create_task`, `create_note`), one step; a note order has no multi-line body, append mode, edit or delete; a background sweeper reconciles stranded orders every 5 minutes (`reconcile` is also a manual call); a handler is cut off after 2
  minutes (`handler_timeout`), well under the lease; the generic `/actions` route still exists for non-work-order approvals;
  dedupe is the same UTC day plus case-folded text; no new environment variables were added. See ADR 0005 and `threat-model.md` (T14 onward).

## Security model

- **Authorization is code, never a prompt.** The model has no tools and its text only ever lands in `summary` and
  in events tagged `model`. Structured fields, Markdown structure and file names come from code.
- **Filesystem:** `resolve_within` denies traversal, missing paths, symlinks and NTFS junctions, even ones that point
  back inside the root. Errors carry a reason code and never echo the path.
- **Git is untrusted input.** A repo's own `.git/config` can name programs git runs (`filter.*.clean`, `core.fsmonitor`,
  gpg, credential helpers, includes). The collector refuses any repo whose local config has a key outside a short
  inert allowlist (`unsafe_repo_config`), skips submodules, ignores system and global config, and runs with a scrubbed
  environment. Repos using LFS or similar filters are therefore refused by design (`beads.role`, which Beads writes and
  git never runs, is accepted). The git directory git really
  reads (and, for a linked worktree, its main repository) must also lie inside `REPO_ROOTS`
  (`gitdir_outside_roots`), so a `.git` file cannot redirect a read to a repository outside the roots. Approve
  the folder that contains the repository and its worktrees, not a worktree on its own.
- **Failures** are recorded as a reason code plus the exception type. Exception messages, paths, prompts and upstream
  text are never stored, logged or returned.
- **Browser access:** the owner token is exchanged once at `POST /session` for a signed, `HttpOnly`,
  `SameSite=Strict` cookie and is never kept by the page. Cookie requests must target an allowed Host
  (`ALLOWED_HOSTS`, default localhost only), writes need the CSRF header, and any `Origin` must be allowed.
  Rotating `OWNER_API_TOKEN` ends every session. Signing out also ends every session, including a copied
  cookie (each cookie carries a generation number that sign-out raises), and so does restarting the API. Signing
  out needs a valid session, so a stranger cannot use it to lock the owner out. Bearer-token clients are unchanged.
- **GUI hosting:** same-origin only; `script-src 'self'`, no framing, `nosniff`. Reports and artifacts render as plain
  text, never HTML.
- **Database:** `sivart_app` can read and insert in `runs`, `run_events` and `artifacts`, and update only a run's
  lifecycle columns. It cannot change a run's skill, manifest hash, input, requester or parent run, cannot delete
  anything, and
  `run_events` is append-only by trigger. `tests/integration/test_db_privileges.py` asserts each denial.
- **Rate limits:** the GUI routes have their own per-client budget (240 a minute) plus the shared failed-token lockout.

### Residual limitations

- The cookie is not `Secure` because the local GUI is plain `http://127.0.0.1`. Do not expose the API beyond
  localhost without a separately reviewed design (TLS, a real identity provider).
- Rate limiters, single-use tracking and the session generation live in the API process; a second API process on the
  same database refuses to start (advisory lock, `api_already_running`).
  Only one worker can run: it takes a Postgres advisory lock first, so a second one exits instead of failing the
  first one's live run during startup recovery.
- Cancelling stops the skill task, but a `git` process already started is allowed to finish (20 second cap).
- On Windows `.env` has no POSIX mode 600; protect the folder with ACLs.
- A hostile model reply cannot change structured output, but it can write misleading prose in `summary`. The GUI
  labels model commentary as unverified.

## Configuration

Set these in `.env` (`.env.example` lists every name):

| Variable | Default | Meaning |
|---|---|---|
| `REPO_ROOTS` | empty (no access) | Folders skills may read, separated like `PATH` (`;` on Windows) |
| `ARTIFACT_ROOT` | `var/artifacts` | Where reports are written (git-ignored) |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1,[::1]` | Hosts a browser session may use |
| `SESSION_TTL_MINUTES` | `480` | Cookie lifetime (5 to 1440) |
| `OLLAMA_MODEL` | unset | Pin the local model for run summaries; unset means the first chat model Ollama has installed, else the no-model fallback. `/propose` only works when this is set |
| `POSTGRES_HOST_PORT` | `5432` | Host port Docker publishes Postgres on (compose only) |
| `OBSIDIAN_VAULT` | empty (tools off) | Your Obsidian vault folder; turns on the `obsidian.*` tools |
| `OWNER_ID` | `owner` | Identity recorded on submitted actions and approval decisions |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | Local Ollama address; loopback http only |
| `PLANNER_MODEL` | unset (built-in default) | Claude model for `/propose` when `ANTHROPIC_API_KEY` is set |
| `VOICE_STT_MODEL` | empty (voice input off) | faster-whisper model name, already on disk (`scripts/fetch_stt_model.py`) |
| `VOICE_TTS_URL` | empty (Windows voices) | Local Chatterbox server; loopback http only |
| `VOICE_TTS_VOICE` | `alloy` | Voice name on that server |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | unset (tracing off) | OpenTelemetry collector address |
| `WEB_DIST` | `apps/web/dist` | Built GUI folder; served only if it exists |

### Obsidian vault

With `OBSIDIAN_VAULT` set to an existing folder, three tools register (restart the API):

- `obsidian.search` and `obsidian.read` (read tier): find and read Markdown notes. Hidden folders
  (`.obsidian`, `.git`, `.trash`), non-`.md` files, symlinks and junctions are never visible, and
  paths go through `resolve_within`.
- `obsidian.write` (external effect, so it always needs your approval and can never be allowlisted):
  `create` makes a new note and never overwrites a different one; `append` adds text once per
  idempotency key (a `<!-- sivart:KEY -->` marker makes a retry a no-op). It cannot create folders.

The vault is not added to `REPO_ROOTS`; skills still cannot read it. Note text is untrusted data.

## Operations

**Run it:** see the README ("The GUI"). Two processes: the API and `python -m apps.worker.main --serve`.

**Reason codes** shown in the GUI: `path_denied`, `unsafe_repo_config`, `not_a_git_repo`, `git_unavailable`,
`git_timeout`, `manifest_changed`, `worker_restarted`, `invalid_input`, `spawn_denied`, `child_failed`,
`propose_denied`, `proposal_unavailable`, `timeout`,
`internal_error`.

**Backup and restore:** the database holds run history; artifacts are files. Back up both together:
run `make backup` (a `pg_dump` into a folder outside the repo, proved by `make restore-check`) and copy `ARTIFACT_ROOT`. After a restore, any artifact whose file is missing or edited is
reported (`404` / `409`) instead of served. Do not put the live database on a network share.

**Rollback:** `uv run alembic downgrade 0005` removes the three run tables and their grants (run history is lost).
The GUI then shows API errors until you upgrade again or check out the earlier commit.

**Worker exit codes** (`python -m apps.worker.main --serve`): `0` stopped normally, `2` no `DATABASE_URL`,
`3` another worker already holds the lock.

**Retention:** run rows and events are kept (the database is append-only); report files are the part that grows.
`uv run python -m scripts.prune_artifacts --days 90` lists run folders whose newest file is older than 90 days;
add `--apply` to delete them. It touches only folders named like a run id, and never follows links. A pruned
report shows as "removed" in the GUI, and the run record keeps the hash it had. Cap on model text: a run records at
most 1200 characters of model commentary, so one chatty reply cannot write unlimited events.

**Windows:** use `127.0.0.1`, not `localhost`, in service URLs. A refused IPv6 connect takes about 2 seconds
there, which made every `localhost` connection slow and the readiness check time out. A native PostgreSQL service
often owns port 5432: set `POSTGRES_HOST_PORT` (for example `55432`) and put the same port in `DATABASE_URL` and
`MIGRATION_DATABASE_URL`.

**Restart behaviour:** on start the worker fails any run a dead worker left `running` or `cancelling`
(`worker_restarted`) before taking new work. Queued runs are kept and run in order.

**Time:** timestamps are stored in UTC and shown in the browser's time zone. There is no scheduler yet, so
missed-run and daylight-saving rules do not apply until Phase 3.

## Browser tests (Playwright)

`cd apps/web && npm run e2e` drives a real Chrome against a **throwaway stack**: `scripts/e2e_stack.py` creates its
own database and login role (inheriting only the app role's privileges), a temp git repo, an API and a worker, and
removes all of it afterwards. Your dev data is never touched. It needs `MIGRATION_DATABASE_URL` (the owner role) in
`.env` or the environment, like the integration tests, and a built GUI (`npm run build`). Set `E2E_CHANNEL=msedge`
to use Edge. No browser is downloaded; CI runners already ship Chrome. The 12 tests cover sign-in and the
no-token-in-storage rule, a full run with its report, a denied folder, emergency stop, the command palette,
deferred modules, theme persistence, sign-out ending a copied cookie, the CSP headers, and the phone layout.

## Writing a skill

1. Define a `SkillManifest` (`packages/skills/manifest.py`): input model with `extra="forbid"`, risk tier, approval,
   timeout. External effects must set `approval_required=True` (the manifest refuses otherwise).
2. Register it explicitly in code (`register(registry)`). Markdown is never trusted as code.
3. Read only through `resolve_within`; never run a shell. Any write or send must go through `ActionGate`, not a
   direct call.
4. Render repo- or model-authored text only inside code spans or a blockquote (see `render_markdown`).
5. Tests: allow, deny and failure paths, and hostile input.
