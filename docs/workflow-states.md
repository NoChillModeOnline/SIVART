# Workflow states

Status: 2026-11-10. Three diagrams are `implemented`: approvals, runs and work orders (section 3). Section 3 was
`proposed` when this file was first written; it is now backed by code and tests that pass (unit and Postgres
integration), but it has not been run against a live desktop. Line numbers drift: functions are named so you can
re-find them.

Owners of a transition: **planner** (deterministic code), **owner** (the human, via an authenticated route),
**executor** (`packages.policy.executor.Executor`), **verifier** (reads back through a separate path). A background
sweeper (`OrchestratorService.sweep_stuck`, every 5 minutes) reconciles stranded in-flight orders by read-back; it never
resends (see section 3, recovery).

## 1. Approval states (implemented)

Source: `packages/policy/approvals.py:14-25`, enforced by the DB trigger in
`migrations/versions/0008_approval_state_machine.py:52-60`. A row must be inserted as `pending`. `denied`,
`expired` and `failed` are terminal. `expired` and `failed` free the idempotency key (partial unique index, same
migration); `consumed` does not.

```mermaid
stateDiagram-v2
    [*] --> pending: ActionGate.submit (external_effect)
    pending --> approved: owner approve
    pending --> denied: owner deny
    pending --> expired: past expires_at (sweeper, or lazily on read/decide)
    approved --> consumed: gate.authorize_approved (compare-and-set)
    approved --> denied: owner revokes before execution
    approved --> expired: past expires_at
    consumed --> failed: executor aborts, handler raises, or a work order spent it and never ran (mark_failed)
    denied --> [*]
    expired --> [*]
    failed --> [*]
    consumed --> [*]: handler returned
```

Recovery: a `consumed` row means "spent"; it is never reopened, because the effect may be partial. A crash after
`consumed` leaves the row there with no further event; operators reconcile by read-back (see
`recovery-runbook.md`). Ciphertext (`sealed_arguments`) is cleared at every terminal transition.

An approval parked by a work order cannot be spent through `POST /approvals/{id}/execute`: that route answers 409
`work_order_approval` (`apps/api/actions.py`, `execute_approved`) and the approval is spent only by
`POST /workorders/{id}/execute`, so the receipt and verification are never skipped.

## 2. Run states (implemented)

Source: `packages/runs/models.py:10-21`. Transitions are conditional UPDATEs in `packages/runs/sql.py`
(`claim_next` :92, `finish` :178, `request_cancel` :199); there is no database trigger on `runs`.
`awaiting_approval` is in the schema but nothing sets it (`docs/sivart-os.md`).

```mermaid
stateDiagram-v2
    [*] --> queued: API starts run (owner)
    queued --> running: worker claim_next (SKIP LOCKED)
    queued --> cancelled: owner cancel
    running --> succeeded: skill returned
    running --> failed: skill raised, timeout, manifest_changed
    running --> cancelling: owner cancel / emergency stop
    cancelling --> cancelled: worker observes cancel_requested
    cancelling --> failed: orphan recovery
    running --> failed: orphan recovery (worker_restarted)
    succeeded --> [*]
    failed --> [*]
    cancelled --> [*]
    note right of running
        awaiting_approval exists in the enum
        but no code transitions to it
    end note
```

Recovery: at worker start, under the advisory lock, `recover_orphans` fails every run still `running` or
`cancelling` with reason `worker_restarted` (`packages/runs/service.py:287`, `packages/runs/worker.py:32,52`).
Child runs are started inline and never claimed from the queue (ADR 0004).

## 3. Work-order states (implemented; unit and integration tests pass; not yet run against a live desktop)

Closed-enum work orders. Only type: `create_task`, with exactly one step, tool `fake.tasks.create`, which is a
**demo adapter** (a row in a local table, not a real task system; ADR 0005). The legal transition table is
`TRANSITIONS` in `packages/orchestrator/transitions.py`, copied below, and mirrored in a database trigger
(`work_orders_enforce_transitions` in `migrations/versions/0011_work_orders.py`). The trigger also allows only
`captured` as an initial state, lets `approval_request_id` change only from NULL, and refuses `completed` unless a
`passed` row exists in `verification_results`. `test_every_transition_pair` (`tests/unit/test_orchestrator.py`)
checks every pair in code; `test_database_trigger_matches_the_transition_table`
(`tests/integration/test_work_orders_postgres.py`) checks that the trigger equals the code table. Orchestration is
`packages/orchestrator/service.py`; routes are `apps/api/workorders.py`.

Status vocabulary (12 values, `ck_work_orders_status`): `captured`, `planned`, `awaiting_approval`, `ready`,
`running`, `verifying`, `completed`, `blocked`, `denied`, `cancelled`, `failed`, `needs_reconciliation`. Terminal:
`completed`, `denied`, `cancelled`, `failed` (empty target sets).

Transition table (from `transitions.py`):

| From | Allowed targets |
|---|---|
| `captured` | `planned`, `blocked`, `cancelled`, `failed` |
| `planned` | `awaiting_approval`, `ready`, `blocked`, `denied`, `cancelled`, `failed` |
| `awaiting_approval` | `ready`, `denied`, `cancelled`, `failed`, `needs_reconciliation` |
| `ready` | `running`, `awaiting_approval`, `needs_reconciliation`, `denied`, `cancelled`, `failed` |
| `running` | `verifying`, `needs_reconciliation`, `cancelled`, `failed` |
| `verifying` | `completed`, `needs_reconciliation`, `cancelled`, `failed` |
| `needs_reconciliation` | `verifying`, `failed` |
| `blocked` | `cancelled` |
| `completed`, `denied`, `cancelled`, `failed` | (none) |

`ready -> awaiting_approval` and `ready -> needs_reconciliation` exist to recover an interrupted `execute`;
`awaiting_approval -> needs_reconciliation` handles an approval spent by something other than this order.

Receipts and verification results are stored only while the order is `running`, `verifying`,
`needs_reconciliation` or `cancelled` (`EVIDENCE_STATES`, `transitions.py`). `cancelled` is included because the
owner can cancel while the action runs; the effect cannot be undone, so it is still recorded.

The edges the service takes today:

```mermaid
stateDiagram-v2
    [*] --> captured: POST /signals (store.create, deduped)
    captured --> planned: planner returned a Plan (_advance)
    captured --> blocked: planner returned Blocked (_advance)
    planned --> awaiting_approval: gate PENDING (_advance)
    planned --> denied: gate DENIED or unexpected (_advance)
    planned --> failed: gate raised, reason gate_error (_advance)
    awaiting_approval --> denied: approval denied or expired, seen by execute or a GET
    awaiting_approval --> needs_reconciliation: approval_consumed (execute)
    awaiting_approval --> ready: execute, approval is approved
    ready --> denied: gate refuses at authorize_approved
    ready --> running: AuthorizedAction minted
    ready --> awaiting_approval: reconcile after the lease, approval still approved (returned_before_run)
    ready --> needs_reconciliation: reconcile after the lease (interrupted)
    running --> failed: executor REJECTED
    running --> needs_reconciliation: handler raised, or reconcile after the lease (interrupted)
    running --> verifying: receipt written
    verifying --> completed: verifier passed
    verifying --> failed: verifier failed, or unknown verifier
    verifying --> needs_reconciliation: verifier inconclusive
    needs_reconciliation --> verifying: reconcile
    captured --> cancelled: owner cancel
    planned --> cancelled: owner cancel
    blocked --> cancelled: owner cancel
    awaiting_approval --> cancelled: owner cancel
    ready --> cancelled: owner cancel
    running --> cancelled: owner cancel
    verifying --> cancelled: owner cancel
    completed --> [*]
    denied --> [*]
    cancelled --> [*]
    failed --> [*]
```

Allowed by the table but taken by no service path: `captured -> failed`, `planned -> ready`, `planned -> blocked`,
`awaiting_approval -> failed`, `ready -> failed`, `needs_reconciliation -> failed` (a failed read-back reaches
`failed` through `verifying`). There is no `blocked -> planned` edge, so "owner supplies missing input" is not built:
a blocked work order can only be cancelled. There is no `needs_reconciliation -> completed` edge: reconcile goes
through `verifying`. `needs_reconciliation -> cancelled` is not allowed, so `cancel` refuses it (`not_cancellable`).

Who moves what, as built (functions in `service.py`):

| Transition | Owner | Function |
|---|---|---|
| (new) -> captured, -> planned or blocked | `submit_signal`; planner is deterministic code (`planner.py`, prefix `add task:`) | `submit_signal`, `_advance` |
| planned -> awaiting_approval, denied, failed | `ActionGate.submit` result | `_advance` |
| awaiting_approval -> ready | owner approves through `/approvals/{id}/approve`, then calls `POST /workorders/{id}/execute` | `execute` |
| ready -> running | `ActionGate.authorize_approved`, then `Executor`. If the move loses to a cancel, the spent approval is marked `failed` (nothing ran) | `execute` |
| running -> verifying | executor succeeded; the receipt row is written before the move | `execute`, `_after_effect` |
| verifying -> completed, failed, needs_reconciliation | verifier read-back only (`verification/create_task.py`); a verifier that raises is inconclusive | `_verify_and_finish` |
| running, ready or verifying -> needs_reconciliation / verifying | owner `POST /workorders/{id}/reconcile`, only after the lease; never calls the tool again | `reconcile` |
| cancellable states -> cancelled | owner `POST /workorders/{id}/cancel`; denies the approval first, then moves | `cancel` |
| awaiting_approval -> denied (denied or expired approval) | `execute`, and also lazily on `GET /workorders` and `GET /workorders/{id}` | `_sync` |

Every move is a compare-and-set on the expected status (`_move`, `OrchestratorError("conflict")`), so two concurrent
`execute` calls cannot both win (`test_two_concurrent_executes_only_one_wins`). Each move appends a
`work_order_events` row (append-only by trigger).

Duplicate signals: the same dedupe key returns the existing order (HTTP 200). A duplicate of an order left at
`captured` or `planned` **resumes it idempotently** (the step key is stored, so the gate replays the same approval
request). The same key with different text is 409 `dedupe_conflict`.

Recovery behaviour for every interrupted state. A background sweeper (`OrchestratorService.sweep_stuck`, every 5 minutes) applies the same
rules as a manual `POST .../reconcile`, which still works:

- `captured`, `planned`: no effect has happened. Submitting the same signal again resumes them; or cancel.
- `blocked`: no effect; cancel only.
- `awaiting_approval`: no effect. A denied or expired approval turns the order `denied` on the next `execute` or `GET`.
- `ready`, `running`, `verifying`: `POST .../reconcile` answers 409 `too_recent` until `DEFAULT_RUNNING_LEASE`
  (10 minutes since the last move) has passed. After it: `ready` with an approval still `approved` goes back to
  `awaiting_approval` (`returned_before_run`, nothing was sent); every other `ready` order, and every `running`
  one, goes to `needs_reconciliation` (`interrupted`); `verifying` is verified again in place. A `ready` order
  whose approval is `consumed` (an execute spent it and never reached `running`) also has that approval marked
  `failed`, but only once the move to `needs_reconciliation` has won: if a slow execute wins `ready -> running`
  first, reconcile answers 409 `conflict` and the approval stays `consumed`. Then the effect is read back. The
  tool is never called again.
- `needs_reconciliation`: `reconcile` reads back. Passed -> `completed` plus a `reconciled` receipt; missing or wrong
  -> `failed`; unreadable -> stays `needs_reconciliation`.

The executor stops waiting for a handler after 2 minutes (`DEFAULT_HANDLER_TIMEOUT`): the action ends `failed` with
reason `handler_timeout`, the approval is marked failed, and the order goes to `needs_reconciliation`, where
read-back decides what happened. The tool is never called again. Known limit: a handler running in a thread cannot be
killed, only abandoned, so one that outlives the 10 minute lease could still write after a failed read-back, and its
late receipt is refused because the order is no longer in an evidence state.

Tests that show these claims (names in `tests/unit/test_orchestrator.py` and
`tests/integration/test_work_orders_postgres.py`): crash between write and receipt reconciles without resending
(`test_crash_between_write_and_receipt_*`); a lying adapter is caught (`test_lying_adapter_is_caught_by_the_verifier`);
a denied approval never reaches the adapter (`test_denied_approval_*`). A real hard kill of the process between the note write and
the receipt is covered by `tests/integration/test_work_orders_kill.py` (one note, then `completed` with a `reconciled`
receipt); the other crash tests simulate the crash.
