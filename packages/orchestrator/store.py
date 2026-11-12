"""Persistence contract for work orders. Every state change is stored before it is acknowledged."""

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol
from uuid import UUID

from packages.orchestrator.models import (
    ActionReceipt,
    Signal,
    Step,
    WorkOrder,
    WorkOrderEvent,
    WorkOrderStatus,
)
from packages.verification.models import VerificationResult


class WorkOrderStore(Protocol):
    async def create(self, signal: Signal, work_order: WorkOrder) -> tuple[WorkOrder, bool]:
        """Store a signal with its captured work order and first event, atomically.

        A signal whose dedupe key exists returns the existing work order and False.
        """
        ...

    async def get(self, work_order_id: UUID) -> WorkOrder | None: ...

    async def signal(self, work_order_id: UUID) -> Signal | None:
        """The signal the work order was created from."""
        ...

    async def approval_is_linked(self, approval_request_id: UUID) -> bool:
        """True if any work order parked this approval request."""
        ...

    async def has_step(self, tool: str, idempotency_key: str) -> bool:
        """True if any work order planned a step with this tool and key (stored before the gate)."""
        ...

    async def list_recent(
        self, limit: int, status: WorkOrderStatus | None = None
    ) -> list[WorkOrder]: ...

    async def add_steps(self, work_order_id: UUID, steps: Sequence[Step]) -> None: ...

    async def steps(self, work_order_id: UUID) -> list[Step]: ...

    async def transition(
        self,
        work_order_id: UUID,
        *,
        expected: WorkOrderStatus,
        to: WorkOrderStatus,
        at: datetime,
        reason: str | None = None,
        approval_request_id: UUID | None = None,
        detail: dict[str, str | int | bool | None] | None = None,
    ) -> WorkOrder | None:
        """Compare-and-set the status and append the event, atomically.

        None if the stored status is not `expected`. Raises IllegalTransitionError if the
        transition table forbids `expected -> to`.
        """
        ...

    async def add_receipt(self, receipt: ActionReceipt) -> bool:
        """Store the receipt and an `action_completed` event.

        False (nothing stored) if the step has one already or the order is not in
        `EVIDENCE_STATES`.
        """
        ...

    async def receipt(self, work_order_id: UUID) -> ActionReceipt | None: ...

    async def add_verification(self, result: VerificationResult) -> bool:
        """Store the result and a `verification` event. False if the order is not in
        `EVIDENCE_STATES`."""
        ...

    async def verification(self, work_order_id: UUID) -> VerificationResult | None:
        """The latest result."""
        ...

    async def events(self, work_order_id: UUID) -> list[WorkOrderEvent]:
        """Oldest first, by seq."""
        ...
