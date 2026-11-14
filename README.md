# SIVART

**S**trategic **I**ntelligence, **V**irtual **A**utomation, **R**easoning & **T**echnology.

SIVART is intended to become an approval-gated personal AI chief of staff and automation platform.
It has an approval-gated policy core, a local-first **web GUI** (SIVART OS) that starts and watches skill runs,
a read-only `project-status` skill, and (tests pass, not yet run against a live desktop) a **work-order
pipeline**: signal, plan, owner approval, execution, receipt, independent verification. The work-order pipeline's
only external-effect tool is `fake.tasks.create`, a **demo adapter** that writes a row to a local table; no real
external system is touched by it. The one other external-effect tool, `obsidian.write`, always needs the owner's
approval. There is no autonomous behavior. This is a development-stage, single-owner system, not production-ready.
See [docs/sivart-os.md](docs/sivart-os.md), [docs/implementation-status.md](docs/implementation-status.md) and
[docs/threat-model.md](docs/threat-model.md).

## Architecture at this stage

```
            ┌────────────┐   /health/live, /health/ready
 client ───▶│  apps/api  │──────────────┐
            └────────────┘              ▼
 apps/web (React + Vite, built to static files, served by apps/api at /)
 apps/worker --serve (claims queued runs)┌──────────┐  ┌───────┐
 apps/discord_bot (refuses w/o token)│ Postgres │   (Docker Compose, localhost-only port)
                                     │ +pgvector│
                                     └──────────┘
 packages/core           typed settings, health-check abstractions
 packages/observability  structlog JSON logging with secret redaction, OpenTelemetry (off by default)
 packages/policy,tools   approval gate, executor, tool registry (the only path to a side effect)
 packages/models         propose-only model backends (Anthropic, Ollama)
 packages/skills         skill manifests, path guard, read-only repo fact collector, project-status
 packages/runtime        model providers (Ollama, no-model fallback) and a local-only router
 packages/runs           run, event and artifact storage, RunService, worker loop
 packages/orchestrator  work orders: planner, state machine, service, Postgres store
 packages/verification  read-back verifiers (create_task)
 packages/{integrations,memory}  empty, reserved for later milestones
```

Python 3.12 (managed by uv), FastAPI, Pydantic, SQLAlchemy (async) + asyncpg, structlog, OpenTelemetry;
React, Vite and Tailwind for the GUI. Ollama is optional local inference only; no models are downloaded by setup.

## Prerequisites

- macOS on Apple Silicon (developed on a MacBook Air M4, 24 GB), or Windows 11 (see below)
- [uv](https://docs.astral.sh/uv/) (Python 3.12 is installed by `make setup`)
- Docker Desktop (Compose v2) with roughly 6-8 GB of memory allocated
- Node.js 22+ and npm, to build the GUI (`apps/web`)
- Git; optionally the `code`/`cursor` shell command

**Windows 11:** `make` is not installed by default, and the Makefile sets `SHELL := /bin/bash`, so it needs Git
Bash (or WSL) plus a `make` binary. Without them, run the underlying commands from the Makefile with
`uv run` (for example `uv run ruff check .`, `uv run pyright`, `uv run pytest`). `tzdata` is installed for you
(Windows has no IANA time zone database). Python file modes do not apply on Windows, so `.env` is not mode 600
there: keep it in a folder only your account can read.

## Setup

```bash
make setup        # installs Python 3.12 + dependencies, creates .env (if missing), installs git hooks
make services-up  # starts PostgreSQL (pgvector) and waits until healthy
make migrate      # applies database migrations (Alembic)
make doctor       # environment health summary
```

`make setup` is idempotent. It never overwrites an existing `.env`.

> If `~/.local/share/uv/python` is owned by root (e.g. from an old `sudo uv`), the Makefile points uv at
> `~/.local/share/uv-python` through `UV_PYTHON_INSTALL_DIR`. Export it yourself when running `uv` outside `make`.

## Environment variables

`.env.example` lists every variable name. `make setup` runs `scripts/gen_dev_secrets.py`, which creates `.env`
(mode 600, git-ignored) with random **development-only** values for the database password and the
encryption key. Credentials for external services stay blank until you add them:
`ANTHROPIC_API_KEY`, `DISCORD_BOT_TOKEN`.

The database has two identities. `DATABASE_URL` is the application role `sivart_app`: it can read and insert, and
update only an approval's decision columns; it cannot delete, run DDL, alter the audit log or rewrite what an
approval was for. `MIGRATION_DATABASE_URL` is the owner, used only by Alembic. `make migrate` applies migrations
and then sets the app role's password from `.env`.

**Secrets must never be committed.** `.env*` is git-ignored (except `.env.example`), logs redact secrets,
and `detect-secrets` runs in pre-commit and CI.

## Running

```bash
make services-up                                       # postgres
uv run uvicorn apps.api.main:create_app --factory --no-proxy-headers  # API on http://127.0.0.1:8000
curl localhost:8000/health/live
curl localhost:8000/health/ready                       # 200 only when postgres answers
uv run python -m apps.worker.main                      # harmless startup check
uv run python -m apps.discord_bot.main                 # exits 2 without DISCORD_BOT_TOKEN
make logs                                              # follow container logs
make services-down                                     # stop; data volumes are kept
```

`compose.yaml` runs Postgres only; the API, worker and GUI run on the host.

Keep `--no-proxy-headers` on every `uvicorn` launch: without it uvicorn trusts `X-Forwarded-For` from
127.0.0.1, and a local caller could pick its own client address and dodge the failed-login lockout.

### The GUI (SIVART OS)

```bash
cd apps/web && npm ci && npm run build      # builds apps/web/dist; the API serves it at http://127.0.0.1:8000/
uv run uvicorn apps.api.main:create_app --factory --no-proxy-headers  # needs DATABASE_URL and OWNER_API_TOKEN
uv run python -m apps.worker.main --serve               # a second process: it executes queued runs
```

Set `REPO_ROOTS` (folders separated like `PATH`, `;` on Windows) in `.env`: skills may read only inside those
folders, and with it empty every run is refused. Sign in with the `OWNER_API_TOKEN` value. `OLLAMA_MODEL` makes
runs use a local model; without it a run still succeeds with a deterministic summary and says so. For GUI
development run `npm run dev` in `apps/web` (port 5173, proxied to the API on 8000). Tests: `npm test`,
`npm run typecheck`.

## Quality commands

| Command | What it does |
|---|---|
| `make lint` | ruff check + format check |
| `make format` | apply ruff fixes and formatting |
| `make typecheck` | pyright (strict) |
| `make test` | pytest with coverage (fails under 80%) |
| `make secrets` | detect-secrets against `.secrets.baseline` |
| `make audit` | pip-audit on locked dependencies |
| `make evals` | live check of your local Ollama model (opt-in, never in CI; see below) |

Pre-commit runs ruff, pyright and detect-secrets. CI (`.github/workflows/ci.yml`) runs lint, type check, tests,
secret scan, dependency audit (pip-audit), `npm audit` for the GUI and desktop app, desktop typecheck/tests/build, Rust tests and `cargo audit` for the
desktop app, browser tests and Compose validation.

## Troubleshooting (Docker Desktop on Apple Silicon)

- **`Cannot connect to the Docker daemon`**: open Docker Desktop (`open -a Docker`) and wait for the whale icon to
  settle; check `docker context show` prints `desktop-linux`.
- **Slow or killed containers**: Docker Desktop > Settings > Resources; 6-8 GB memory is plenty for this stack.
- **Image pull fails with an architecture error**: all images used here publish `linux/arm64`; avoid forcing
  `--platform linux/amd64`.
- **Port already in use** (5432 for Postgres, set by `POSTGRES_HOST_PORT`; 8000 for the API): stop the other
  process (`lsof -nP -iTCP:5432 -sTCP:LISTEN`; on Windows `netstat -ano | findstr :5432`).
- **Postgres refuses to start after changing `POSTGRES_PASSWORD`**: the password is fixed when the volume is
  first created. Either restore the old value or remove the volume yourself (this deletes the data).
- **Low disk space**: Docker data and caches grow; `docker system df` shows usage.

## Current limitations

- Tools: `notes.create` (internal write), the opt-in `obsidian.*` tools, and `fake.tasks.create`, an
  external-effect tool by risk tier that is a **FAKE demo adapter** (a local `fake_tasks` row). Nothing can act
  outside this machine. The approval path is exercised by tests and by the work-order routes below.
- Work orders: only the type `create_task`, with one step. Nothing sweeps stuck work orders; reconcile is a manual call,
  allowed only after a 10 minute lease, and the executor has no handler timeout. Duplicate detection is the same
  UTC day plus case-folded text, or an explicit `dedupe_key` (reused with different text: 409 `dedupe_conflict`).
  A work-order approval is spent only via `/workorders/{id}/execute`; `/approvals/{id}/execute` answers 409
  `work_order_approval`. The generic `/actions` route still exists for other approvals. The crash tests
  simulate a crash; they do not SIGKILL a process.
- Single-use tracking of authorized actions is per process and in memory; run one API process.
- Skills do not go through the approval gate yet: the one skill, `project-status`, is read-only and needs no
  approval. A skill that writes or sends must be wired to `ActionGate` before it is registered.
- The GUI has Approvals, Command and Workflows pages. They are unit-tested, and `e2e/workflows.spec.ts` approves,
  denies, executes and cancels through them; CI runs it. Nothing has been run against a live desktop yet.
  Automations, memory, research, content and settings pages are not built; the sidebar marks them Deferred. There is
  no scheduler yet: runs start only from the GUI. The desktop's autonomy control is a UI label only.
- The model only writes a summary sentence. It gets no tools. The Claude Agent SDK adapter is not built, so the
  hosted-model path for runs is absent (the `/propose` route still supports Anthropic).
- Cancelling a run stops the skill, but a `git` command already started is allowed to finish (20 second limit).
- The owner API uses one static token. Rate limiting and a failed-token lockout exist (per process); keep the
  API bound to localhost. Browser sessions are a signed cookie derived from that token: rotating the token,
  signing out, or restarting the API ends every session.
- The app runs as the least-privilege `sivart_app` role only once `.env` has `MIGRATION_DATABASE_URL`. New
  setups get it; an older `.env` needs `uv run python scripts/gen_dev_secrets.py --upgrade`, then `make migrate`.
  The owner role can still bypass the audit triggers, so its credentials must stay out of the running app.
- The CI workflow (including the Postgres `integration` and browser `e2e` jobs) runs on every pull request and on
  pushes to `main`.

## Policy and approval core

`packages/tools` (risk-tiered tool registry, strict argument models, call fingerprints) and `packages/policy`
(default-deny engine, approval state machine, `ActionGate`, Postgres stores). Flow: a proposed `ToolCall` goes to
`ActionGate.submit`; reads and allowlisted internal writes are authorized, external effects wait for the owner's
approval, everything else is denied. Approvals are bound to the exact tool, arguments and idempotency key, expire,
and can be spent once. Every step is written to an append-only `audit_log`; if the audit write fails, nothing is
authorized.

### Approval API (owner only)

Enabled only when `OWNER_API_TOKEN` is set in `.env` (at least 32 characters; `gen_dev_secrets.py` creates one,
`--upgrade` adds it to an existing `.env`). Without it every endpoint answers 503.

Owner endpoints are rate limited per client address (429 with `Retry-After`): 60 requests a minute across
`/approvals` and `/actions` (`/signals` and `/workorders` share the GUI budget of 240), 10 a minute for `/propose`, and a lockout after 5 bad tokens in a minute, which also
blocks the right token until the window passes. Requests with a bad token never spend the request budget. The
counters live in the API process, so a restart resets them; that is enough for one owner on one process.

```bash
TOKEN=...   # the OWNER_API_TOKEN value from your .env
curl -H "Authorization: Bearer $TOKEN" 'localhost:8000/approvals?status=pending'
curl -H "Authorization: Bearer $TOKEN" localhost:8000/approvals/<id>
curl -X POST -H "Authorization: Bearer $TOKEN" localhost:8000/approvals/<id>/approve
curl -X POST -H "Authorization: Bearer $TOKEN" localhost:8000/approvals/<id>/deny
```

Responses show redacted arguments plus `hidden_fields`, the names of arguments the approver cannot see in full.
Deciding twice or after expiry returns 409; an unknown id returns 404; a missing or wrong token returns 401.

### Submitting and executing tool calls (owner only)

```bash
curl -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' localhost:8000/actions \
  -d '{"tool": "notes.create", "arguments": {"title": "hello", "body": "first note"}, "idempotency_key": "note-1"}'
curl -X POST -H "Authorization: Bearer $TOKEN" localhost:8000/approvals/<id>/execute
```

`POST /actions` puts the call through the gate: 200 `executed` if policy allows it, 202 `pending_approval` with a
`request_id` if it needs approval, 403 `denied` with the policy reason otherwise. `POST /approvals/<id>/execute`
runs an approved request exactly once, using the arguments that were stored encrypted (`ENCRYPTION_MASTER_KEY`)
when it was requested; it returns 409 if the request is not approved, already spent or expired. A tool failure
returns 502 with the error type only. Repeating a `notes.create` call with the same key returns the same note;
reusing a key for different content fails.

How an action is protected on its way to a tool: the gate signs each `AuthorizedAction` with a per-process secret,
and the executor refuses anything unsigned, altered, older than five minutes or already run.

### Proposing a call with the model

`POST /propose` asks Claude which registered tool fits a free-text request and returns the answer for review:

```bash
curl -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' localhost:8000/propose \
  -d '{"request": "remember to buy milk"}'
```

It exists only when `OWNER_API_TOKEN` and a model backend are set. With `OLLAMA_MODEL` set (for example
`qwen3.5:latest`, served by a local Ollama at `OLLAMA_BASE_URL`) the model runs on this machine and nothing leaves
it; that takes precedence. Otherwise `ANTHROPIC_API_KEY` selects Claude, using `PLANNER_MODEL` (default
`claude-sonnet-5-5`). A local model must support tool calling, and a small one proposes less reliably; bad output
is still rejected the same way. The response is `proposed` (a normalized `tool_call` you can POST to `/actions`),
`no_proposal`, `invalid` (the model asked for an unknown tool or arguments the tool forbids) or `unavailable`
(502, a reason code only). The route is given no gate and no executor, so it cannot submit or run anything. The
model never sees or chooses the idempotency key: it is derived from the request and the proposed call, so
repeating a proposal is a safe retry.

Evals: `tests/evals/test_proposer_adversarial.py` feeds 25 hostile or sloppy model replies through both backends and
the real route on every CI run. `make evals` runs a live check of your local model (needs Ollama running): it
scores how often benign requests become a `notes.create` proposal and how often questions or hostile prompts
wrongly do. Rerun it whenever you change the model, the system prompt or a tool description.

### Work orders (owner only, demo adapter)

A signal that starts with `add task:` becomes a work order for the **fake** `fake.tasks.create` tool. Anything else
is stored as `blocked` (`unsupported_request`). The planner is code, so the text cannot pick a tool or skip approval.

```bash
# 1. submit a signal: 201 with a new work order, 200 with the existing one for a duplicate
curl -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' localhost:8000/signals \
  -d '{"text": "add task: renew passport", "dedupe_key": "optional"}'
# 2. read it: status should be awaiting_approval, with approval.request_id
curl -H "Authorization: Bearer $TOKEN" 'localhost:8000/workorders?status=awaiting_approval'
curl -H "Authorization: Bearer $TOKEN" localhost:8000/workorders/<id>
# 3. approve through the existing approvals route, then run and verify
curl -X POST -H "Authorization: Bearer $TOKEN" localhost:8000/approvals/<request_id>/approve
curl -X POST -H "Authorization: Bearer $TOKEN" localhost:8000/workorders/<id>/execute
# other actions
curl -X POST -H "Authorization: Bearer $TOKEN" localhost:8000/workorders/<id>/cancel
curl -X POST -H "Authorization: Bearer $TOKEN" localhost:8000/workorders/<id>/reconcile
```

`execute` answers 200 whatever the outcome: read `status`. A work order is `completed` only when a verifier reads the
task back and it matches; `receipt` (the action that ran, `adapter: "fake"`) is shown apart from `verification`.
`reconcile` settles an interrupted action by reading back and never resends; it answers 409 `too_recent` until the 10 minute lease has passed since
`running`, `ready` or `verifying`. Refusals are 409 with a reason code (`not_awaiting_approval`, `approval_pending`, `approval_spent`,
`conflict`, `not_cancellable`, `not_reconcilable`), 404 `unknown_work_order`, 422 for a bad signal. Responses never
carry tool arguments, idempotency keys or sealed data. These routes also accept the browser session cookie (with the
CSRF header on writes), as `/approvals` and `/actions` now do. States: [docs/workflow-states.md](docs/workflow-states.md).

## Next milestone

Run the slice against a live desktop, then
memory search over an approved vault folder, then a scheduler that creates runs through the same `RunService`. A real
connector replacing the fake adapter needs its own design review (ADR 0005). The
Claude Agent SDK adapter waits for an `ANTHROPIC_API_KEY`; the SDK must not be used with a claude.ai login. Any skill
with an external effect needs a design review before it is built.
