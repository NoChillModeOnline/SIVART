# 0004. Sub-agents are specialist skills run as child runs

Status: accepted, 2026-11-05 (partly supersedes 0002)

## Context

SIVART OS ran one skill per run and the model had no way to delegate. The owner wants sub-agents: specialists a task
can hand work to. The safety rules stay as they were: a model's reply is a proposal, never an action; only
`ActionGate` authorizes and only `Executor` runs handlers; the worker is one process holding an advisory lock.

## Decision

- A **sub-agent is a registered skill** (its own manifest, input model, prompt and timeout) started by another skill
  as a **child run**: its own `runs` row with `parent_run_id`, its own events, status and artifacts. Code decides what
  may spawn, never the model: the parent's manifest names the skills it may start (`spawns`, pinned in the manifest
  hash), one level deep (a child cannot spawn), at most 4 children per run, and never a skill that needs approval.
- A child runs **inline, inside the parent's execution**. Queueing it and waiting would deadlock, because the single
  worker is busy running the parent. The child is created and claimed by id; `claim_next` never takes a child, so a
  stray queued child cannot run alone.
- The parent's status events record `child_started` and `child_finished`. A failed or cancelled child raises
  `ChildRunFailed`; the parent may handle it and degrade, or fail with `child_failed`.
- **Cancellation:** cancelling or timing out a parent ends its running child (`cancelled`) instead of leaving it
  `running` until the next worker start. Cancelling only the child fails the parent cleanly.
- `parent_run_id` is set at insert only. `sivart_app` has no UPDATE on it (asserted in `test_db_privileges.py`).

## Consequences

- Reason codes added: `spawn_denied`, `child_failed`.
- Sub-agents read through the same path guard and give the model no tools, exactly like any skill.
- Proposing approval-gated tool calls from a sub-agent is a separate step (a narrow proposal sink that can only park
  a call for the owner and never receives an `AuthorizedAction`); until it lands, sub-agents cannot cause effects.
- `awaiting_approval` is still unused; a run that proposes a call will finish and leave the approval for the owner.
