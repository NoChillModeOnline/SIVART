# Project structure

Navigation map. Rules live in `CLAUDE.md`; design lives in `ARCHITECTURE.md`. Update this file when you add,
move or remove a directory.

## Top level
| Path | Role |
|---|---|
| `apps/api` | FastAPI owner API: actions, approvals, runs, session, propose, voice |
| `apps/worker` | The only process that executes skills (`--serve`) |
| `apps/discord_bot` | Discord client of the API |
| `apps/web` | Web GUI (hash routes) |
| `apps/desktop` | Tauri 2 desktop shell, a thin client of the owner API |
| `packages/core` | Settings, health checks |
| `packages/observability` | Logging (secret redaction), tracing |
| `packages/tools` | Tool registry and call validation |
| `packages/policy` | Policy engine, approvals, `ActionGate`, executor, Postgres stores |
| `packages/models` | Model proposers (untrusted output becomes a `Proposal`) |
| `packages/skills`, `packages/runs`, `packages/runtime` | Skills, run store/service, providers |
| `packages/voice` | Speech-to-text (`transcribe.py`) and text-to-speech (`speak.py`) |
| `packages/orchestrator`, `packages/memory`, `packages/integrations` | Empty placeholders (`.gitkeep` only), reserved for later milestones |
| `migrations/` | Alembic revisions |
| `tests/{unit,integration,contract,security,evals}` | Python tests |
| `scripts/` | Dev helpers |
| `docs/` | `sivart-os.md`, `sivart-desktop.md`, `adr/` |

## Desktop (`apps/desktop`)
| Path | Role |
|---|---|
| `src-tauri/src` | Rust: owner-API poller (`poll.rs`), system stats (`stats.rs`), tray, IPC |
| `src/main.tsx` | Entry: picks the Tauri event feed or the demo feed |
| `src/layouts` | `Shell` (panes), `TopBar` (HUD), `CommandPalette`, `IconRail` |
| `src/components/left` | Context files, MCP servers, token gauge |
| `src/components/center` | Artifact canvas, Monaco diff, terminal, runs panel |
| `src/components/right` | Sub-agents and checkpoints |
| `src/components/pipeline` | Scanner, Planner, Worker, Auditor DAG (2D and 3D) |
| `src/components/hitl` | Approval modal |
| `src/components/ui` | Shared primitives (`frame`, `button`, `badge`, ...) |
| `src/store` | Zustand stores (pipeline, system, connection, terminal, runs, ...) |
| `src/lib` | IPC, events, demo feed, halt, panes, perf, speech |
| `src/index.css`, `tailwind.config.js` | Design tokens (`--c-*`), fonts (Inter, JetBrains Mono) |
