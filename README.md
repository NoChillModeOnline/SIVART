# SIVART

SIVART is a personal AI chief of staff. The goal is an AI that does more than answer questions: it understands what
you're trying to get done, makes a plan, carries out the actions you've authorized, learns your preferences, and
coordinates other specialized systems along the way. The name stands for Strategic Intelligence, Virtual Automation,
Reasoning & Technology.

The kind of thing it's meant to handle:

> "Sivart, check the infrastructure, review anything that needs my attention, resolve the issues you can safely
> handle, and give me a summary."

> "Sivart, coordinate my meetings tomorrow, prepare the information I'll need, and make sure everything is ready
> before I start working."

That's where it's headed, not where it is. Today SIVART is a development-stage system for one owner on one machine,
and it does nothing on its own. A model can suggest a tool call, but plain code decides what happens, and anything
with an effect outside the machine waits for you to approve it. Autonomy gets added later, one reviewed piece at a
time.

What works today:

- **Approval core.** Every tool call goes through a gate. Reads and a short list of internal writes go through,
  external effects wait for you, and everything else is denied. Each step lands in an append-only audit log.
- **SIVART OS.** A local web GUI that starts and watches skill runs, with a desktop app around it
  ([docs/sivart-desktop.md](docs/sivart-desktop.md)).
- **One skill.** `project-status` reads a repo and summarizes it. It is read-only.
- **Work orders.** A request becomes a plan, you approve it, it runs, and a separate check reads the result back. The
  only action wired up is `fake.tasks.create`, a demo adapter that writes a row to a local table, so nothing real is
  touched. The tests pass, but it hasn't been run against a live desktop yet.

It isn't production-ready. More detail is in [docs/sivart-os.md](docs/sivart-os.md),
[docs/implementation-status.md](docs/implementation-status.md) and [docs/threat-model.md](docs/threat-model.md).

## How it's laid out

- `apps/api` is the FastAPI service. It also serves the built GUI at `/`.
- `apps/web` is the React, Vite and Tailwind GUI.
- `apps/worker` runs queued skill runs (`--serve`). `apps/discord_bot` exits unless a token is set.
- `packages/core` and `packages/observability` hold settings, health checks, and JSON logging that redacts secrets.
- `packages/tools` and `packages/policy` hold the tool registry, the approval gate and the executor. This is the
  only path to a side effect.
- `packages/models` and `packages/runtime` hold the model backends (Anthropic, Ollama) and a local-only router. Models
  can only propose.
- `packages/skills`, `packages/runs`, `packages/orchestrator` and `packages/verification` hold skills, run storage,
  work orders and the read-back checks.
- `packages/integrations` and `packages/memory` are empty for now.

The stack is Python 3.12 (managed by uv), FastAPI, Pydantic, SQLAlchemy with asyncpg, and Postgres with pgvector.
Ollama is optional and only used for local inference. Setup doesn't download any models.

## Prerequisites

- macOS on Apple Silicon (built on a MacBook Air M4 with 24 GB) or Windows 11
- [uv](https://docs.astral.sh/uv/); `make setup` installs Python 3.12
- Docker Desktop (Compose v2) with about 6-8 GB of memory
- Node.js 22+ and npm, for the GUI
- Git

On Windows, `make` isn't installed by default and the Makefile sets `SHELL := /bin/bash`, so you need Git Bash or
WSL plus a `make` binary. Without them, run the commands from the Makefile with `uv run` (for example
`uv run ruff check .`, `uv run pyright`, `uv run pytest`). `tzdata` is installed for you because Windows has no time
zone database. File modes don't apply on Windows, so `.env` won't be mode 600 there; keep it somewhere only your
account can read.

## Setup

```bash
make setup        # installs Python 3.12 and dependencies, creates .env if missing, installs git hooks
make services-up  # starts Postgres (pgvector) and waits until it's healthy
make migrate      # applies the database migrations (Alembic)
make doctor       # environment health summary
```

`make setup` is safe to rerun and never overwrites an existing `.env`.

> If `~/.local/share/uv/python` is owned by root (say, from an old `sudo uv`), the Makefile points uv at
> `~/.local/share/uv-python` through `UV_PYTHON_INSTALL_DIR`. Export it yourself when you run `uv` outside `make`.

## Environment variables

`.env.example` lists every variable. `make setup` runs `scripts/gen_dev_secrets.py`, which writes `.env` (mode 600,
git-ignored) with random development-only values for the database password and encryption key. Credentials for
outside services stay blank until you add them: `ANTHROPIC_API_KEY` and `DISCORD_BOT_TOKEN`.

The database has two identities. `DATABASE_URL` is the app role, `sivart_app`. It can read and insert, and it can
update only an approval's decision columns. It can't delete, run DDL, alter the audit log, or rewrite what an
approval was for. `MIGRATION_DATABASE_URL` is the owner, and only Alembic uses it. `make migrate` applies the
migrations, then sets the app role's password from `.env`.

Never commit secrets. `.env*` is git-ignored (except `.env.example`), logs redact secrets, and `detect-secrets` runs in
pre-commit and CI.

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

`compose.yaml` runs Postgres only. The API, worker and GUI run on the host.

Always start `uvicorn` with `--no-proxy-headers`. Without it, uvicorn trusts `X-Forwarded-For` from 127.0.0.1, and a
local caller could pick its own client address and dodge the failed-login lockout.

### The GUI (SIVART OS)

```bash
cd apps/web && npm ci && npm run build      # builds apps/web/dist; the API serves it at http://127.0.0.1:8000/
uv run uvicorn apps.api.main:create_app --factory --no-proxy-headers  # needs DATABASE_URL and OWNER_API_TOKEN
uv run python -m apps.worker.main --serve               # a second process: it executes queued runs
```

Set `REPO_ROOTS` in `.env` (folders separated like `PATH`, so `;` on Windows). Skills can only read inside those
folders, and with it empty every run is refused. Sign in with the `OWNER_API_TOKEN` value. Set `OLLAMA_MODEL` to have
runs use a local model; without it, a run still succeeds with a plain summary and says so. For GUI development, run
`npm run dev` in `apps/web` (port 5173, proxied to the API on 8000). Tests are `npm test` and `npm run typecheck`.

## How approvals work

A proposed `ToolCall` goes to `ActionGate.submit`. Reads and allowlisted internal writes are authorized, external
effects wait for the owner's approval, and everything else is denied. An approval is tied to the exact tool,
arguments and idempotency key. It expires and can be spent once. Every step goes into the append-only `audit_log`,
and if the audit write fails, nothing is authorized.

The HTTP routes (approvals, actions, `/propose`, signals and work orders) are in [docs/api.md](docs/api.md).
Work-order states are in [docs/workflow-states.md](docs/workflow-states.md).

## Outlook calendar (read-only)

SIVART can read several Outlook calendars (work, school and personal) and never writes to one. Sign-in is off until
you register an app with Microsoft; nothing here is needed to run anything else.

1. In the Microsoft Entra admin center, register an app. Supported accounts: **any organizational directory and
   personal Microsoft accounts**. Platform: **Mobile and desktop applications**. Add the redirect URI
   `http://127.0.0.1:8765/integrations/outlook/callback` (the portal's text box refuses `http://127.0.0.1`, so add it in
   the app **manifest**; the path must be exactly that, Microsoft matches on it). API permission: delegated
   **Calendars.ReadBasic** only. There is no client secret. Try "Allow public client flows" **off** first, and turn it
   on only if sign-in asks for it. For Exchange shared calendars (optional, work or school only) also add delegated
   **Calendars.Read.Shared**, list the mailboxes in `OUTLOOK_SHARED_MAILBOXES`, and sign in again.
2. Put the app's Application (client) ID in `.env` as `OUTLOOK_CLIENT_ID`. It is an id, not a secret. Leave
   `OUTLOOK_AUTHORITY`, `OUTLOOK_REDIRECT_URI` and `OUTLOOK_TOKEN_CACHE_DIR` blank unless you need to change them.
3. Restart the API. `GET /integrations/outlook` (owner only) shows what is missing, or the accounts and how sign-in
   stands. `POST /integrations/outlook/sign-in` with `{"label": "Work", "kind": "work"}` returns the Microsoft address
   to open in your browser. `kind` is `work` or `school`; a personal account is detected on its own. Run it once per
   account.

How it works, and what to expect:

- Microsoft sends the browser back to a small page on **its own listener, `127.0.0.1` only** (port 8765 by default,
  the port in `OUTLOOK_REDIRECT_URI`). That listener serves that one page and nothing else. The owner API gets no
  public route. If the port is taken, the API still starts, and sign-in reports `sign_in_unavailable`.
- Tokens are never stored in Postgres, `.env`, logs or API responses. They are kept in a folder outside this repo,
  **encrypted by the platform's own store (Windows DPAPI, macOS Keychain)**. Where the platform offers none (for
  example headless Linux), they are kept **in memory only**, so a restart means signing in again. There is no
  plaintext fallback. `cache_persisted` in the status says which one you have.
- The redirect carries the sign-in code in its address. The code is single use, bound to a secret that never leaves
  this process, and valid for 10 minutes; logs and traces never see it.
- Not verified here: Windows DPAPI and macOS Keychain encryption, how a tenant that blocks user consent looks to the
  browser, and a real account end to end. They need your own sign-in test (see `docs/phase-2-plan.md`).
- `calendar.sync` refuses an Outlook account until sign-in is configured. It never shows sample data for a real account.

The owner routes for the calendar (all owner-only; a cookie write needs the CSRF header; `GET`s and small writes share the
run budget, a sync uses the owner budget like `POST /actions`):

| Route | What it does |
|---|---|
| `GET /integrations/calendar/accounts` | Accounts that are not removed, each with a `demo` flag, when it last synced and when it last succeeded, plus `demo_accounts_enabled` so a GUI never guesses from a refused request |
| `DELETE /integrations/calendar/accounts/{id}` | Remove an account: tokens are forgotten first, then it is hidden. Nothing is deleted; safe to repeat |
| `GET /integrations/calendar/accounts/{id}/calendars` | The account's calendars and whether each is on. Empty (`synced: false`) until the first sync |
| `PATCH /integrations/calendar/accounts/{id}/calendars/{calendar_id}` | `{"enabled": true or false}`. A calendar that is off shows no events |
| `GET /integrations/calendar/events?start=&end=` | Events in a UTC window of at most 45 days, at most 500 (`truncated` says if more), optional `account_id` filters |
| `POST /integrations/calendar/accounts/{id}/sync` | `{"idempotency_key": "..."}` (one per button press; repeating it replays the answer). Through the same gate and executor as every tool |
| `POST /integrations/calendar/demo-accounts` | Only when `DEMO_CALENDAR_ENABLED=true`: a clearly labelled demo account with sample events, to try the app without Microsoft |

Subjects, locations and calendar names are shown to you by the events and calendars `GET`s and by nothing else: never in a
log, an audit row, an error or a sync report (threat model T24). Organizers, attendees and message bodies are never returned.

## Checks

| Command | What it does |
|---|---|
| `make lint` | ruff check and format check |
| `make format` | apply ruff fixes and formatting |
| `make typecheck` | pyright (strict) |
| `make test` | pytest with coverage (fails under 80%) |
| `make secrets` | detect-secrets against `.secrets.baseline` |
| `make audit` | pip-audit on locked dependencies |
| `make evals` | live check of your local Ollama model; opt-in and never in CI |

Pre-commit runs ruff, pyright and detect-secrets. CI (`.github/workflows/ci.yml`) runs on every pull request and on
pushes to `main`. It covers lint, type checks, tests (including the Postgres `integration` job and browser `e2e`),
the secret scan, `pip-audit`, `npm audit`, the desktop app's typecheck, tests, build, Rust tests and `cargo audit`,
and Compose validation, and runs the whole non-integration test suite a second time on Windows (`test-windows`).

`npm audit` has no way to ignore one advisory, so CI runs it twice per app: once on what the app ships
(`--omit=dev`, any severity, no exceptions), and once on everything through `scripts/check_npm_audit.py`, which fails on
any advisory not listed there with a reason (and on a report it cannot read). Today it lists one: a picomatch ReDoS in
build tooling that has no fixed release yet. Remove the entry when one is published; the script says when it is gone.

pytest prints the reason for every skipped test (`-rs`). A test that cannot set itself up (for example, it cannot
create a symlink) fails in CI instead of skipping, because a skip there would look like a pass. The only tests that
skip by design:

| Test | Skips when | Where it does run |
|---|---|---|
| `test_denies_an_ntfs_junction_that_escapes` | not on Windows (junctions are an NTFS feature) | the `test-windows` CI job |
| `test_the_cache_folder_is_private_to_the_owner` | on Windows (NTFS ignores POSIX modes; the user profile's ACL applies) | the Linux `test` job |
| `test_the_local_model_picks_tools_sensibly` | `RUN_LIVE_EVALS` is not `1` (it needs a local model) | `make evals`, by hand; never in CI |
| `tests/integration/*` | no database reachable locally (fails in CI) | the `integration` CI job |

`make evals` needs Ollama running. It scores how often ordinary requests become a `notes.create` proposal, and how
often questions or hostile prompts do by mistake. Rerun it when you change the model, the system prompt or a tool
description. The adversarial proposer tests (`tests/evals/test_proposer_adversarial.py`) run on every CI run.

## Troubleshooting (Docker Desktop on Apple Silicon)

- **`Cannot connect to the Docker daemon`**: open Docker Desktop (`open -a Docker`), wait for the whale icon to
  settle, and check that `docker context show` prints `desktop-linux`.
- **Slow or killed containers**: Docker Desktop > Settings > Resources. 6-8 GB is plenty for this stack.
- **Image pull fails with an architecture error**: every image here publishes `linux/arm64`, so don't force
  `--platform linux/amd64`.
- **Port already in use** (5432 for Postgres, set by `POSTGRES_HOST_PORT`; 8000 for the API): stop the other process
  (`lsof -nP -iTCP:5432 -sTCP:LISTEN`, or `netstat -ano | findstr :5432` on Windows).
- **Postgres won't start after changing `POSTGRES_PASSWORD`**: the password is fixed when the volume is first
  created. Restore the old value, or remove the volume yourself (this deletes the data).
- **Low disk space**: `docker system df` shows what Docker is using.

## Current limitations

- Nothing can act outside this machine. The tools are `notes.create` (an internal write), the opt-in `obsidian.*`
  tools (which always need approval), `fake.tasks.create`, the demo adapter, and `calendar.sync`, a read that
  copies one calendar account into local tables (only the owner API starts it; a model cannot, and nothing calls it
  yet from the GUI).
- Work orders only handle one type, `create_task`, with one step. Stuck work orders aren't swept; you reconcile them
  by hand.
- Run one API process and one worker. Rate limits, lockouts and single-use tracking live in memory.
- Skills don't go through the approval gate yet. `project-status` is read-only, so it doesn't need to. A skill that
  writes or sends has to be wired to `ActionGate` before it's registered.
- The GUI has Approvals, Command and Workflows pages. Automations, memory, research, content and settings aren't
  built, and there's no scheduler, so runs start only from the GUI. The desktop app's autonomy control is just a label.
- The model writes a summary sentence and gets no tools. The Claude Agent SDK adapter isn't built, so runs can't use a
  hosted model yet (`/propose` still supports Anthropic).
- The owner API uses one static token, so keep the API bound to localhost. Browser sessions are a signed cookie
  derived from that token. Rotating the token, signing out, or restarting the API ends every session.
- The app runs as the least-privilege `sivart_app` role only once `.env` has `MIGRATION_DATABASE_URL`. New setups get
  it. An older `.env` needs `uv run python scripts/gen_dev_secrets.py --upgrade`, then `make migrate`. The owner role
  can still bypass the audit triggers, so keep its credentials out of the running app.

The full list, with the smaller limits, is in [docs/implementation-status.md](docs/implementation-status.md).

## What's next

Run the slice against a live desktop. After that: memory search over an approved vault folder, then a scheduler that
creates runs through the same `RunService`. A real connector to replace the fake adapter needs its own design review
(ADR 0005). The Claude Agent SDK adapter waits for an `ANTHROPIC_API_KEY`, and the SDK must not be used with a
claude.ai login. Any skill with an external effect gets a design review before it's built.

For Google Calendar, shared Exchange calendars, local iCloud, and scheduled refresh, see [Calendar staging](docs/calendar-staging.md).
