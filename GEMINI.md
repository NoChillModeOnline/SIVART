@AGENTS.md

# Gemini Integration Entry

`AGENTS.md` is the shared governance and review source of truth for this repository. This file only adapts Gemini CLI to that shared context; do not duplicate rules here.

## Startup

1. **At the start of a task, enter the governed flow in `AGENTS.md` before any file edit or completion claim — decide up front, not at the edit moment. No silent direct edits.**
2. Use `/memory show` when you need to inspect the active Gemini context.
3. Use `/memory refresh` after this file or `AGENTS.md` changes during an active session.

## Review

Use `AGENTS.md ## Review guidelines` for review priorities. For phase/gate details, read the referenced `.agent/workflows/*.md` files instead of inferring process from this adapter.


<!-- ACX:MERGED -->
---

## Project-specific (original GEMINI.md)

# GEMINI.md

Guidance for Gemini-based tools in SIVART. The rules are the same for every agent, so they live in one place:

- Follow `CLAUDE.md` (non-negotiable rules, layout, checks to run before finishing).
- Use `ARCHITECTURE.md` for the system map and `README.md` for setup and commands.

Short version: model output is a proposal, never an action. Every external side effect goes through the policy
and approval layer (`ActionGate`, then `Executor`). Never log secrets, never read or print `.env`, and run
`make lint && make typecheck && make test && make secrets` before calling work complete.
