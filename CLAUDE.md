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
  Proposals (`docs/adr/0009-proposal-sink.md`): a run asks for an effect only through `ctx.propose`, for a tool its
  manifest lists in `proposes`; `ProposalSink` accepts only `external_effect` tools, derives the key in code and
  stores sealed arguments in `run_proposals`. The worker never holds the gate, sealer or approvals store; a proposal
  meets `ActionGate` only in the owner's `POST /proposals/{id}/approve`. Status changes follow `TRANSITIONS` in
  `packages/runs/proposals.py` and the 0016 trigger; `sivart_app` may update only `status`, `decided_at` and
  `approval_request_id`.
- Work orders (`packages/orchestrator`, `packages/verification`, `apps/api/workorders.py`, `docs/adr/0005-*`): a signal
  becomes a work order of a closed enum type; code, never the text or a model, picks the tool, scope and risk. State
  changes follow the transition table in `transitions.py` and the DB trigger (`docs/workflow-states.md`); persist
  before acknowledging. Every step runs through `ActionGate` and `Executor`; completion needs a passed verifier that
  reads the effect back through a path separate from the adapter's return value. After a possible write with an
  unknown outcome, reconcile by read-back; never resend. `fake.tasks.create` is a demo adapter and stays out of the
  proposer registry. Responses and history carry reason codes, never arguments, keys or exception messages.
- Calendar (`packages/calendar`, `docs/adr/0007-*`, `docs/calendar-setup.md`): providers (Graph, Google, iCloud via
  classic Outlook, demo) are read-only (no write call exists) and fail with `ProviderError` subclasses carrying a code,
  never provider text. A connection is identified by (provider, subject); its confirmed email is display and sign-in
  hint only and never merges connections. Event text is `UntrustedText` and never reaches an audit row, log, error
  body, tool argument, approval card, fetch report or any response except `GET /calendar/months/{month}` and
  `GET /calendar/connections/{id}/calendars`, built by `_event_view` and `_source_view` in `apps/api/calendar_routes.py`,
  the only callers of `reveal()` (T24; organizer and attendees are never returned). Months are fetched only by
  `calendar.fetch_month` (`external_read`, gate registry only, allowlisted in `apps/api/main.py`) through
  `request_fetch`; keys are derived in code (`MonthService`, `AutoRefresher`). A month is replaced only by
  `CalendarStore.apply_month` after that calendar's fetch fully succeeded; a failure never hides anything, and one
  connection's failure never touches another's. A connection with no configured provider is refused, never served
  sample data. Sign-in (`packages/calendar/auth`, `apps/api/calendar_runtime.py`, `apps/api/calendar_callback.py`, T22
  and T23): only `auth/microsoft.py` imports `msal`; codes, states, verifiers and tokens are never logged, returned or
  stored in the DB, and failures are reason codes. Tokens persist only through `msal-extensions` encryption outside the
  repo and every approved root, else in memory; never add a plaintext fallback. The callbacks are not owner routes:
  each provider's listener is bound to `127.0.0.1` only, serves one path with fixed responses that reflect nothing,
  writes no access line (`SilentProtocol`), keeps `proxy_headers` off and has a per-client failure limit. Redirect
  hosts are `127.0.0.1`. Routes that start sign-in use `OwnerAccess.guard`; the GUI opens only Microsoft's and Google's
  own sign-in hosts; the setup guide shows console addresses as text to copy and links to none (ADR 0008). Sign-in
  app ids pasted into Integrations (`PUT /calendar/providers/{provider}/credentials`, `packages/calendar/auth/clients.py`)
  are checked, kept only in the encrypted token store (else memory), and never in a response, log or error; `.env` wins.
- GUI (`apps/web`): hash routes only; never store the owner token or render report text as HTML; keep colours as
  tokens in `index.css`. New API types are mirrored by hand in `src/lib/types.ts`. Check with `npm run typecheck`,
  `npm test` and `npm run build`, then `npm run e2e` (real Chrome against a throwaway stack from
  `scripts/e2e_stack.py`; never point it at dev data). Add a spec for each new screen or security behavior.
- Desktop (`apps/desktop`, see `docs/sivart-desktop.md`): the Rust side is a thin client of the owner API. It never
  exposes a shell to the API or to models. The user-only Coding Agents tab may launch the installed Claude Code
  Codex, or Google Antigravity CLI executable in a PTY from an approved root, or open the fixed Perplexity website. `apply_file_patch` stays refused. Keep error strings as
  reason codes, never response bodies; the one exception is a server `detail` on a 403, 404, 409, 422 or 503, which
  passes only if it is an exact entry of the fixed `DETAIL_CODES` list in `api.rs` (a 401 never does). The desktop has
  no calendar sign-in command: connecting or reconnecting an account happens in the web app. The Rust side may read `OWNER_API_TOKEN` from `.env` to sign in (the token never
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


<!-- ACX:MERGED -->
---

## Agentic OS (framework entry)

@AGENTS.md

# Claude Integration Entry

`AGENTS.md` is auto-injected above via `@import` — governance rules, gates, and state model are already in context. This file only adds Claude-specific dispatch. **Do NOT duplicate rules from AGENTS.md here.**

## Startup (every conversation)

1. **At the start of a task, enter the governed flow in `AGENTS.md` before any file edit or completion claim — decide up front, not at the edit moment. No silent direct edits.**
2. Classify task scope from the user's message:
   - `tiny-fix` (< 3 files, no semantic change) → execute directly (diff + 1-line verification).
   - `quick-win` (1–2 modules, clear scope) → read SSoT (Step 3), skip Step 4.
   - `feature` / `architecture-change` / `hotfix` / uncertain → continue.
3. Read `.agentcortex/context/current_state.md` (SSoT). *(Skip for tiny-fix.)*
4. Read `.agent/rules/engineering_guardrails.md`. *(Skip for tiny-fix and quick-win.)*
5. If `.agentcortex/context/work/<worklog-key>.md` exists, read to resume. *(Skip for tiny-fix.)*
6. If `.agentcortex/context/private/downstream-capabilities.yaml` declares `knowledge_sources:`, read that block; before planning or reviewing a change in a KB-routed domain, consult the declared KB per `AGENTS.md §vNext State Model`. A task outside the KB's routes needs no KB read. *(Skip for tiny-fix; absent file = nothing to read.)*

Conditional loading skips what a smaller classification does not need. Full mechanics: `AGENTS.md §vNext State Model`.

## Slash Commands

`/command` dispatches via `.claude/commands/<command>.md` → canonical workflow at `.agent/workflows/<command>.md`.

## Skills

Skill metadata: `.agent/skills/*`. Full instructions: `.agents/skills/*/SKILL.md`. Activation and cache policy: `AGENTS.md §Skill Safety & Precedence` and `§Shared Phase Contracts`.

## Validate

Run `.agentcortex/bin/validate.sh` (bash) or `.agentcortex/bin/validate.ps1` (PowerShell).
