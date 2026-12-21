# 0005. Work orders, independent verification and a fake external-effect adapter

Status: accepted, 2026-11-10 (builds on 0002 and 0004; changes no safety rule)

## Context

Until now the approval path (`ActionGate`, `Executor`) was exercised only by `notes.create`, an internal write, and by
tests. Nothing tracked a request from the owner's words to a verified effect, and success was whatever the handler
returned. The owner wants the whole path (signal, plan, approval, execution, receipt, verification, recovery) proven
end to end before any real connector (email, calendar, tasks) is built. A real connector would add credentials and a
real blast radius to every bug in that path.

## Decision

- A **work order** (`packages/orchestrator`) is the durable record of one request. Its states and legal transitions
  are one table in code (`transitions.py`) mirrored by a database trigger (migration 0011); a test compares them.
  Events are append-only; steps, receipts, verification results and signals are immutable; `sivart_app` can update
  only a work order's lifecycle columns and can delete nothing.
- The **planner is deterministic code**. Signal text may select a known type (`add task: <title>`) and fill a title.
  It never names a tool, risk tier or approval rule, and the idempotency key is derived in code (`derive_key`).
  Anything else becomes `blocked` with a reason code. No model is involved in this slice.
- The **gate and executor are unchanged and not bypassed**. The service submits the call to `ActionGate`, waits for
  the owner's approval through the existing `/approvals` routes, and runs it only through `Executor`.
- A work order is `completed` only when a **verifier** reads the effect back through a separate path
  (`packages/verification`, `TaskReader.read_back`). The verifier cannot call `create` and never sees the executor's
  output. A verifier that cannot read yields `needs_reconciliation`, not success.
- After an interruption the service **reconciles by reading back and never resends**
  (`POST /workorders/{id}/reconcile`). The receipt is written before the move to `verifying`.
- The only adapter is **FAKE**: tool `fake.tasks.create` (`packages/tools/fake_tasks.py`), risk tier
  `EXTERNAL_EFFECT`, writing to a local `fake_tasks` table with a unique idempotency key. It is mounted in the owner
  API's policy registry only, never in the proposer's registry. Receipts and responses carry `adapter: "fake"`.
  It exists to test the path; it does not touch any real task system.
- `/approvals` and `/actions` now accept the signed session cookie as well as the bearer token, through
  the shared `OwnerAccess` guard and limiters, so the web GUI and desktop can approve without holding the token.

## Consequences

- The path has tests for the allow, deny, expiry, replay, concurrent-execute, lying-adapter, cancel and
  crash-and-reconcile cases, and Postgres tests for the trigger and privileges. A live desktop run is still
  outstanding.
- An approval linked to a work order is spent only through `POST /workorders/{id}/execute`; the generic
  `POST /approvals/{id}/execute` answers 409 `work_order_approval`, so receipt and verification cannot be skipped. The
  database refuses `completed` without a `passed` verification row and changes to `approval_request_id` after it is set.
- Known limits: one type and one step per work order; dedupe is the same UTC day plus case-folded text (or an
  explicit `dedupe_key`, which cannot be reused with different text); nothing swept stuck work orders when this was written (a sweeper landed in PR #84), so reconcile was
  a manual call, allowed for `running`, `ready` and `verifying` only after a 10 minute lease; the executor has no
  handler timeout then (a handler now gets 2 minutes, `DEFAULT_HANDLER_TIMEOUT`), so a handler running past the lease could lose the race (a late receipt was refused); the generic
  `/actions` route still exists for non-work-order approvals; `blocked` cannot be resumed, only cancelled.
- Replacing the fake adapter with a real one needs its own design review: a real read-back path, provider and target
  scope in the approval fingerprint, and credential handling. The fake adapter must not be presented as a real
  integration anywhere in the GUI or docs.
- Memory, a free-form agent loop, a scheduler and budgets remain unbuilt; this ADR does not start them.
