"""The work-order state machine. Migration 0011 mirrors this table in a database trigger.

The trigger stops illegal moves, not every path around approval: planned -> ready is allowed, so a
hand-written UPDATE can reach `ready`, and with an inserted passed verification, `completed`, with
no side effect run. Running a tool still needs the ActionGate and Executor.
"""

from packages.orchestrator.models import WorkOrderStatus as S

TRANSITIONS: dict[S, frozenset[S]] = {
    S.CAPTURED: frozenset({S.PLANNED, S.BLOCKED, S.CANCELLED, S.FAILED}),
    S.PLANNED: frozenset(
        {S.AWAITING_APPROVAL, S.READY, S.BLOCKED, S.DENIED, S.CANCELLED, S.FAILED}
    ),
    S.AWAITING_APPROVAL: frozenset(
        {S.READY, S.DENIED, S.CANCELLED, S.FAILED, S.NEEDS_RECONCILIATION}
    ),
    # ready -> awaiting_approval / needs_reconciliation: recovery of an interrupted execute.
    S.READY: frozenset(
        {S.RUNNING, S.AWAITING_APPROVAL, S.NEEDS_RECONCILIATION, S.DENIED, S.CANCELLED, S.FAILED}
    ),
    S.RUNNING: frozenset({S.VERIFYING, S.NEEDS_RECONCILIATION, S.CANCELLED, S.FAILED}),
    S.VERIFYING: frozenset({S.COMPLETED, S.NEEDS_RECONCILIATION, S.CANCELLED, S.FAILED}),
    S.NEEDS_RECONCILIATION: frozenset({S.VERIFYING, S.FAILED}),
    S.BLOCKED: frozenset({S.CANCELLED}),
    S.COMPLETED: frozenset(),
    S.DENIED: frozenset(),
    S.CANCELLED: frozenset(),
    S.FAILED: frozenset(),
}


class IllegalTransitionError(Exception):
    def __init__(self, source: S, target: S) -> None:
        super().__init__(f"illegal work order transition {source} -> {target}")


def can_transition(source: S, target: S) -> bool:
    return target in TRANSITIONS[source]


# A receipt or verification may be stored only while the action is in flight or being settled. A
# cancelled order is included because the owner can cancel while the action runs: the effect cannot
# be undone, so it is still recorded. Never completed, failed, denied, blocked or pre-run orders.
EVIDENCE_STATES = frozenset({S.RUNNING, S.VERIFYING, S.NEEDS_RECONCILIATION, S.CANCELLED})
