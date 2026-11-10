# AGENTS.md

Guidance for Codex and other agent tools in SIVART. The rules are the same for every agent, so they live in one place:

- Follow `CLAUDE.md` (non-negotiable rules, layout, checks to run before finishing).
- Use `ARCHITECTURE.md` for the system map and `README.md` for setup and commands.

Short version: model output is a proposal, never an action. Every external side effect goes through the policy
and approval layer (`ActionGate`, then `Executor`). Never log secrets, never read or print `.env`, and run
`make lint && make typecheck && make test && make secrets` before calling work complete.
