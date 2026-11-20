# CLAUDE.md

Project guidance for Claude Code in SIVART, an approval-gated personal AI chief of staff.
Read `README.md` for setup and commands.

## Non-negotiable rules

- Preserve typed interfaces: full annotations, Pydantic models at boundaries, pyright strict stays green.
- Never bypass the policy or approval layer. Every external side effect goes through it.
- Never execute an external side effect directly from model output. Model output is a proposal; deterministic
  application code decides and acts.
- Keep authorization in deterministic application code, never in prompts or model judgment.
- Write tools must be idempotent (idempotency keys, safe retries).
- Redact secrets from logs (`packages/observability/logging.py`); never log or print credentials, tokens or keys.
- All database changes go through Alembic migrations; no ad-hoc DDL outside `scripts/db-init`.
- Every tool and every policy decision gets tests, including the denial paths.
- Do not introduce unrestricted shell or browser access, and do not add them as tools.
- Do not add dependencies without a stated justification; run `make audit` after changes to `uv.lock`.
- Never commit secrets. `.env*` stays git-ignored except `.env.example`.

## Before marking work complete

```bash
make lint && make typecheck && make test && make secrets
```

All four must pass, and say so only if they actually ran. Follow TDD: failing test first, then implementation.

## Layout

- `apps/` runnable services (`api`, `worker`, `discord_bot`, `web`); `packages/` shared libraries. See
  `docs/sivart-os.md` for the GUI, skills and runs, and `docs/adr/` for why they differ from the original brief.
- `packages/core` settings and health checks; `packages/observability` logging and tracing.
- `packages/tools` tool registry and call validation; `packages/policy` engine, approvals, `ActionGate`,
  Postgres stores. Only `ActionGate` may produce an `AuthorizedAction`; executors must accept nothing else.
- New tools: declare a risk tier, forbid extra argument fields, give write tools an idempotency key, add tests
  for the allow, deny and approval paths. External effects can never be allowlisted. An `external_read` tool (a
  read from a provider) runs without approval only if it is named in the engine's `external_read_allowlist`, is
  mounted in the gate registry only (never the proposer's), and needs an idempotency key.
- Tool handlers run only through `packages.policy.executor.Executor`, which verifies the gate's seal and runs each
  action once. Never call a handler directly, build an `AuthorizedAction` by hand, or share an `ActionSealer`
  outside the gate/executor pair. Write handlers must be idempotent on the key (see `packages/tools/notes.py`).
- Never log or return handler exception messages or tool arguments; report the exception type only.
  `sealed_arguments` is ciphertext for the gate alone and must never be serialized.
- Table changes: edit `packages/policy/db.py` and add an Alembic revision (`make migrate`);
  `test_models_match_migrations` fails on drift. `audit_log` is append-only; never work around its triggers.
- Database roles: the app connects as `sivart_app` (`DATABASE_URL`); only Alembic uses the owner
  (`MIGRATION_DATABASE_URL`). Each migration must grant `sivart_app` exactly what new tables need; never grant
  DELETE, TRUNCATE or ownership, and add the denied statements to `tests/integration/test_db_privileges.py`.
- Model proposers (`packages/models`, route in `apps/api/propose.py`): a model's reply is untrusted text that may
  become a `Proposal`, never an action. `build_propose_router` takes the registry only; never give it the gate,
  executor or a handler. Idempotency keys come from `derive_key` in code; never offer one to the model in a tool
  schema or accept one in arguments. A new backend must reuse `wire_names` and `proposal_for`, return a reason
  code on every failure, and never log or return prompts, arguments or upstream error text. Add it to the
  `BACKENDS` table in `tests/evals/test_proposer_adversarial.py` so it faces the same hostile replies.
- Every owner route is guarded by the one `OwnerAccess` object in `apps/api/auth.py` (shared failed-auth
  lockout, one request budget per `Budget`, session signer, Host/Origin/CSRF checks). A new owner router takes
  `access: OwnerAccess`, uses `access.guard(Budget.X)` (only login passes `login=True`), and is wired from
  `create_app`. `tests/unit/test_owner_route_sweep.py` sweeps every route (401 without credentials, 429 at
  its budget); a deliberately public route must be added to its explicit allowlist. Tests that do not care
  about limits use `OwnerAccess.unlimited` (via `tests.fakes.owner_access`); production wiring never does.
- Skills (`packages/skills`) and runs (`packages/runs`, `packages/runtime`): a skill is registered explicitly in
  code with a `SkillManifest` (input model forbids extras; external effects require approval). Only `RunService`
  executes skills, and only the worker (`apps.worker.main --serve`) calls it; the API starts, watches and cancels
  runs. Only one worker may run: it takes a Postgres advisory lock before recovering orphans, which fail every
  started run. Skills read only through `resolve_within` and `collect_facts` (which also checks the git directory is
  inside the approved roots); never run a shell, and route any write or send
  through `ActionGate`. Model output reaches a run only as `summary` text and `model`-tagged events; give the model no
  tools. Record failures as a reason code plus exception type, never messages, paths or prompts. The collector
  refuses repos whose local git config can name a program; widen its allowlist only with a test that the key is inert.
  Sub-agents (`docs/adr/0004-sub-agents.md`): a skill starts another only through `ctx.spawn`, which `RunService` runs
  inline as a child run (`parent_run_id`); what may spawn is code (the parent manifest's `spawns`, depth one, at most
  `MAX_CHILDREN_PER_RUN`, never a skill that needs approval). A child is never queued for the worker and
  `claim_next` never takes one; `parent_run_id` is insert-only for `sivart_app`.
- Work orders (`packages/orchestrator`, `packages/verification`, `apps/api/workorders.py`, `docs/adr/0005-*`): a signal
  becomes a work order of a closed enum type; code, never the text or a model, picks the tool, scope and risk. State
  changes follow the transition table in `transitions.py` and the DB trigger (`docs/workflow-states.md`); persist
  before acknowledging. Every step runs through `ActionGate` and `Executor`; completion needs a passed verifier that
  reads the effect back through a path separate from the adapter's return value. After a possible write with an
  unknown outcome, reconcile by read-back; never resend. `fake.tasks.create` is a demo adapter and stays out of the
  proposer registry. Responses and history carry reason codes, never arguments, keys or exception messages.
- Calendar (`packages/integrations/outlook`, `docs/adr/0006-*`, `docs/phase-2-plan.md`): providers are read-only (no
  write call exists) and return typed failures with a code, never provider text. Event text is `UntrustedText` and
  never reaches an audit row, log, error body, tool argument, approval card, sync report or any response except the
  two owner-only GETs `GET /integrations/calendar/events` and `.../accounts/{id}/calendars`, which show subject,
  location and calendar name (at most 500 characters each; never organizer, attendees or body) through the view
  functions in `apps/api/calendar_routes.py`, the only callers of `reveal()` (threat model T24). A sync is requested
  only by `POST /integrations/calendar/accounts/{id}/sync` or `POST /actions`, through `ActionGate` and `Executor`. `calendar.sync` is an `external_read`
  tool: gate registry only (never proposable), named in `external_read_allowlist` in `apps/api/main.py`, run through
  `request_sync`. Events are hidden only by `CalendarStore.apply_calendar_snapshot` after that calendar's fetch fully
  succeeded; an error never hides anything. A store that cannot be read ends a sync `inconclusive`, never success.
  An account with no provider is refused, never served fake data. The accounts of different people or mailboxes are
  never merged: an event's key is (account, calendar, provider event id). Sign-in (`outlook/auth.py`,
  `apps/api/integrations.py`, `docs/threat-model.md` T22 and T23): only `auth.py` imports `msal`; MSAL's
  objects, codes, states, verifiers and tokens are never logged, returned or stored, and failures are reason codes. The
  token cache is persisted only through `msal-extensions` encryption outside the repo and every approved root, else
  kept in memory; never add a plaintext fallback or a client secret. The sign-in callback is not an owner route: it
  lives on its own listener bound to `127.0.0.1` (never another address), serving one path with fixed responses that
  reflect nothing, no access line (`SilentProtocol`: uvicorn logs by whether the shared `uvicorn.access` logger has a
  handler, and that line carries the code and state), `proxy_headers` off, uvicorn's signals and logging left alone,
  and a per-client failure limit. The redirect URI host must be `127.0.0.1`. Routes that start or show sign-in use
  `OwnerAccess.guard`; `GraphCalendarProvider` is given to a sync only once Outlook is configured.
- GUI (`apps/web`): hash routes only; never store the owner token or render report text as HTML; keep colours as
  tokens in `index.css`. New API types are mirrored by hand in `src/lib/types.ts`. Check with `npm run typecheck`,
  `npm test` and `npm run build`, then `npm run e2e` (real Chrome against a throwaway stack from
  `scripts/e2e_stack.py`; never point it at dev data). Add a spec for each new screen or security behavior.
- Desktop (`apps/desktop`, see `docs/sivart-desktop.md`): the Rust side is a thin client of the owner API. It never
  exposes a shell to the API or to models. The user-only Coding Agents tab may launch the installed Claude Code
  Codex, or Google Antigravity CLI executable in a PTY from an approved root, or open the fixed Perplexity website. `apply_file_patch` stays refused. Keep error strings as
  reason codes, never response bodies; the one exception is a server `detail` on a 403, 404, 409, 422 or 503, which
  passes only if it is an exact entry of the fixed `DETAIL_CODES` list in `api.rs` (a 401 never does). The desktop has
  no calendar sign-in command: adding a Microsoft account happens in the web app. The Rust side may read `OWNER_API_TOKEN` from `.env` to sign in (the token never
  reaches the web view, a log or a return value) plus the non-secret `SIVART_API_URL`, `SIVART_APPROVED_ROOTS`,
  `REPO_ROOTS` and `SIVART_CONTEXT_FILES`; no other `.env` key is read, and the last non-empty value of a key wins
  (as in the API). Check with `npm run typecheck`, `npm test`, `cargo test`.
- Evals: `tests/evals/test_proposer_adversarial.py` is deterministic and runs in CI. `make evals` runs the live
  local-model eval (needs Ollama; opt-in via `RUN_LIVE_EVALS=1`, never in CI). Rerun it after changing the system
  prompt, the tool descriptions or the model, and add a case for every real failure you find.
- `tests/{unit,integration,contract,security,evals}`; `migrations/` for Alembic; `scripts/` for dev helpers.

## Environment notes

- Python 3.12 via uv. Managed Pythons live in `~/.local/share/uv-python` (`UV_PYTHON_INSTALL_DIR`, set by the Makefile).
- PostgreSQL (pgvector) runs only in Docker (`make services-up`); do not install it natively.
- Ollama is optional local inference. Do not pull models without being asked.
- Do not read or print `.env`.

## Agent skills

### Issue tracker

GitHub Issues via the `gh` CLI (`NoChillModeOnline/SIVART`). See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: root `GLOSSARY.md` plus `docs/adr/`. See `docs/agents/domain.md`.
