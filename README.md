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

- No model calls, tools, memory, policy or approval layer yet; nothing can take an external action.
- The worker only performs a startup check; the Discord bot never connects; `apps/web` is empty.
- No database schema or Alembic migrations yet.
- Integration tests against the Compose services are not written yet (health checks were verified manually).

## Next milestone

Policy and approval core: Alembic setup, the tool registry with typed schemas, a deterministic policy engine, and an
approval queue with an audit log, so every future side effect passes through an explicit, testable gate.
