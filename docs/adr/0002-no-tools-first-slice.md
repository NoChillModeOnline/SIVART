# 0002. The first skill gives the model no tools

Status: accepted, 2026-11-02

## Context

The brief calls for the Claude Agent SDK as the runtime. The SDK runs its own tool loop with built-in shell and file
tools; SIVART forbids unrestricted shell or browser access and requires every side effect to pass `ActionGate`.
The SDK's documentation also requires API-key (or cloud provider) authentication for products built on it, and no
`ANTHROPIC_API_KEY` is configured.

## Decision

`project-status` is read-only by construction: code gathers the repository facts, and one model turn with no tools
writes a short summary. The provider interface (`packages/runtime`) is what an SDK adapter will implement later.
Routing is local-only and deterministic (Ollama if configured and installed, else a no-model fallback); it never
escalates to a paid provider by itself.

## Consequences

- Nothing a model says can act. Worst case is misleading prose in `summary`.
- When the SDK adapter is added it must start with `allowed_tools=[]`, then route `can_use_tool` into
  `PolicyEngine`, and run in a separate process with a scrubbed environment.
- The `awaiting_approval` run status is reserved for approval-gated skills.
