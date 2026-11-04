# ARCHITECTURE.md

SIVART is an approval-gated personal AI chief of staff. Model output is a proposal; deterministic code decides
and acts. Rules live in `CLAUDE.md`; this file is the map.

## Flow

1. A caller (GUI, desktop app, Discord bot) asks the API for an action or a run.
2. `packages/tools` validates the call against the tool registry (risk tier, no extra fields).
3. `packages/policy` evaluates it. `ActionGate` allows, denies or parks it for owner approval, and is the only
   producer of an `AuthorizedAction`.
4. `packages.policy.executor.Executor` verifies the gate's seal and runs the handler once (idempotent on the key).
5. Every decision is appended to `audit_log` (append-only).

## Layout

| Path | Role |
|---|---|
| `apps/api` | FastAPI owner API: actions, approvals, runs, proposals, session auth, voice. |
| `apps/worker` | The only process that executes skills (`--serve`); one worker, guarded by a Postgres advisory lock. |
| `apps/web` | Browser GUI (hash routes). |
| `apps/desktop` | Tauri 2 shell: a thin client of the owner API. No shell, no process spawning. |
| `apps/discord_bot` | Discord front end. |
| `packages/core` | Settings and health checks. |
| `packages/observability` | Logging (secret redaction) and tracing. |
| `packages/tools` | Tool registry and call validation. |
| `packages/policy` | Policy engine, approvals, `ActionGate`, Postgres stores. |
| `packages/models` | Model proposers (untrusted text to `Proposal`). |
| `packages/skills`, `packages/runs`, `packages/runtime` | Skills, run service and store, model providers. |
| `migrations/` | Alembic revisions; the only way to change the schema. |
| `tests/` | `unit`, `integration`, `contract`, `security`, `evals`. |

## Data

PostgreSQL (pgvector) and Redis run in Docker (`make services-up`). The app connects as `sivart_app`; only Alembic
uses the owner role.

## Approved folders

Skills and the desktop app read project files only inside approved roots: `REPO_ROOTS` for the API and
`SIVART_APPROVED_ROOTS` for the desktop app (which falls back to `.env`, then `REPO_ROOTS`).

See `docs/sivart-os.md`, `docs/sivart-desktop.md` and `docs/adr/` for detail, and `PROJECT_STRUCTURE.md` for a
directory map.
