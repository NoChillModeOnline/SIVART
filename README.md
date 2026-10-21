# SIVART

**S**trategic **I**ntelligence, **V**irtual **A**utomation, **R**easoning & **T**echnology.

SIVART is intended to become an approval-gated personal AI chief of staff and automation platform.
This repository is at the **development-foundation stage**: a verified local environment, a minimal
API/worker/bot skeleton, and quality tooling. No model calls, external actions or autonomous behavior exist yet.

## Architecture at this stage

```
            ┌────────────┐   /health/live, /health/ready
 client ───▶│  apps/api  │──────────────┐
            └────────────┘              ▼
 apps/worker (startup check only)   ┌──────────┐  ┌───────┐
 apps/discord_bot (refuses w/o token)│ Postgres │  │ Redis │   (Docker Compose, localhost-only ports)
 apps/web (placeholder)              │ +pgvector│  └───────┘
                                     └──────────┘
 packages/core           typed settings, health-check abstractions
 packages/observability  structlog JSON logging with secret redaction, OpenTelemetry (off by default)
 packages/{orchestrator,policy,tools,integrations,memory,models}  empty, reserved for later milestones
```

Python 3.12 (managed by uv), FastAPI, Pydantic, SQLAlchemy (async) + asyncpg, Redis, structlog, OpenTelemetry.
Ollama is optional local inference only; no models are downloaded by setup.

## Prerequisites

- macOS on Apple Silicon (developed on a MacBook Air M4, 24 GB)
- [uv](https://docs.astral.sh/uv/) (Python 3.12 is installed by `make setup`)
- Docker Desktop (Compose v2) with roughly 6-8 GB of memory allocated
- Node.js 22+ (only for the future Next.js control panel)
- Git; optionally the `code`/`cursor` shell command

## Setup

```bash
make setup        # installs Python 3.12 + dependencies, creates .env (if missing), installs git hooks
make services-up  # starts PostgreSQL (pgvector) and Redis and waits until healthy
make migrate      # applies database migrations (Alembic)
make doctor       # environment health summary
```

`make setup` is idempotent. It never overwrites an existing `.env`.

> If `~/.local/share/uv/python` is owned by root (e.g. from an old `sudo uv`), the Makefile points uv at
> `~/.local/share/uv-python` through `UV_PYTHON_INSTALL_DIR`. Export it yourself when running `uv` outside `make`.

## Environment variables

`.env.example` lists every variable name. `make setup` runs `scripts/gen_dev_secrets.py`, which creates `.env`
(mode 600, git-ignored) with random **development-only** values for the database password and the signing and
encryption keys. Credentials for external services stay blank until you add them:
`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `DISCORD_BOT_TOKEN`, `DISCORD_APPLICATION_ID`.

The database has two identities. `DATABASE_URL` is the application role `sivart_app`: it can read and insert, and
update only an approval's decision columns; it cannot delete, run DDL, alter the audit log or rewrite what an
approval was for. `MIGRATION_DATABASE_URL` is the owner, used only by Alembic. `make migrate` applies migrations
and then sets the app role's password from `.env`.

**Secrets must never be committed.** `.env*` is git-ignored (except `.env.example`), logs redact secrets,
and `detect-secrets` runs in pre-commit and CI.

## Running

```bash
make services-up                                       # postgres + redis
uv run uvicorn apps.api.main:create_app --factory      # API on http://127.0.0.1:8000
curl localhost:8000/health/live
curl localhost:8000/health/ready                       # 200 only when postgres and redis answer
uv run python -m apps.worker.main                      # harmless startup check
uv run python -m apps.discord_bot.main                 # exits 2 without DISCORD_BOT_TOKEN
make logs                                              # follow container logs
make services-down                                     # stop; data volumes are kept
```

The `api`, `worker`, `discord_bot` and `web` services in `compose.yaml` are placeholders behind the `app`
profile and are not started by default.

## Quality commands

| Command | What it does |
|---|---|
| `make lint` | ruff check + format check |
| `make format` | apply ruff fixes and formatting |
| `make typecheck` | pyright (strict) |
| `make test` | pytest with coverage (fails under 80%) |
| `make secrets` | detect-secrets against `.secrets.baseline` |
| `make audit` | pip-audit on locked dependencies |

Pre-commit runs ruff, pyright and detect-secrets. CI (`.github/workflows/ci.yml`) runs lint, type check, tests,
secret scan, dependency audit, dependency review (pull requests) and Compose validation.

## Troubleshooting (Docker Desktop on Apple Silicon)

- **`Cannot connect to the Docker daemon`**: open Docker Desktop (`open -a Docker`) and wait for the whale icon to
  settle; check `docker context show` prints `desktop-linux`.
- **Slow or killed containers**: Docker Desktop > Settings > Resources; 6-8 GB memory is plenty for this stack.
- **Image pull fails with an architecture error**: all images used here publish `linux/arm64`; avoid forcing
  `--platform linux/amd64`.
- **Port already in use** (5432, 6379, 8000, 3000): stop the other process (`lsof -nP -iTCP:5432 -sTCP:LISTEN`).
- **Postgres refuses to start after changing `POSTGRES_PASSWORD`**: the password is fixed when the volume is
  first created. Either restore the old value or remove the volume yourself (this deletes the data).
- **Low disk space**: Docker data and caches grow; `docker system df` shows usage.

## Current limitations

- One tool exists: `notes.create`, an internal write to the local database. No tool has an external effect, so
  nothing can act outside this machine, and the approval path is exercised only by tests.
- Executing an approved request spends the approval even if the tool then fails; a retry needs a new approval.
- Encrypted arguments are dropped when a request is consumed, denied or expired, but a request that simply goes
  stale keeps them until something touches it (there is no background sweeper yet).
- Single-use tracking of authorized actions is per process and in memory; run one API process.
- No model calls or memory. The worker only performs a startup check; the Discord bot never connects;
  `apps/web` is empty.
- The owner API uses one static token and has no rate limiting or lockout; keep the API bound to localhost.
  Only the owner submits tool calls; no model proposes them yet.
- The app runs as the least-privilege `sivart_app` role only once `.env` has `MIGRATION_DATABASE_URL`. New
  setups get it; an older `.env` needs `.venv/bin/python scripts/gen_dev_secrets.py --upgrade`, then `make migrate`.
  The owner role can still bypass the audit triggers, so its credentials must stay out of the running app.
- The CI workflow (including the Postgres/Redis `integration` job) has not run on GitHub yet; nothing is pushed.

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
`/approvals` and `/actions`, 10 a minute for `/propose`, and a lockout after 5 bad tokens in a minute, which also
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

## Next milestone

Put the proposer inside an orchestrator (LangGraph) whose only capability is proposing `ToolCall`s to the gate,
with evals for refusals and prompt-injection attempts, plus the housekeeping the gate still lacks: a sweeper that
persists expiry and clears stale ciphertext, rate limiting on the owner API, and the first approval-requiring
tool (which needs an external-effect design review before it is built).
