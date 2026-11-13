"""Typed records for the work-order pipeline. All frozen; unknown fields are rejected."""

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_SIGNAL_LENGTH = 2000
MAX_DEDUPE_KEY_LENGTH = 128
MAX_TITLE_LENGTH = 200


class WorkOrderType(StrEnum):
    """Closed set. A new type needs code (planner, verifier) and a migration, never model output."""

    CREATE_TASK = "create_task"


class WorkOrderStatus(StrEnum):
    CAPTURED = "captured"
    PLANNED = "planned"
    AWAITING_APPROVAL = "awaiting_approval"
    READY = "ready"
    RUNNING = "running"
    VERIFYING = "verifying"
    COMPLETED = "completed"
    BLOCKED = "blocked"
    DENIED = "denied"
    CANCELLED = "cancelled"
    FAILED = "failed"
    NEEDS_RECONCILIATION = "needs_reconciliation"


class EventKind(StrEnum):
    STATUS = "status"
    ACTION_COMPLETED = "action_completed"
    VERIFICATION = "verification"


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


def _aware(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return moment


class Signal(_Frozen):
    """Normalized owner input. Untrusted text: it never selects a tool or a permission."""

    id: UUID
    source: Literal["owner"]
    text: str = Field(min_length=1, max_length=MAX_SIGNAL_LENGTH)
    dedupe_key: str = Field(min_length=1, max_length=MAX_DEDUPE_KEY_LENGTH)
    received_at: datetime

    @model_validator(mode="after")
    def _check(self) -> Self:
        _aware(self.received_at)
        return self


# Statuses that only make sense once the planner matched a type.
_TYPED = frozenset(WorkOrderStatus) - {
    WorkOrderStatus.CAPTURED,
    WorkOrderStatus.BLOCKED,
    WorkOrderStatus.DENIED,
    WorkOrderStatus.CANCELLED,
    WorkOrderStatus.FAILED,
}


class WorkOrder(_Frozen):
    id: UUID
    signal_id: UUID
    type: WorkOrderType | None  # None only while unplanned or blocked (nothing matched)
    status: WorkOrderStatus
    params: dict[str, str]
    requested_by: str
    reason: str | None = None  # stable code for the latest transition
    approval_request_id: UUID | None = None
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def _check(self) -> Self:
        _aware(self.created_at)
        _aware(self.updated_at)
        if self.type is WorkOrderType.CREATE_TASK:
            title = self.params.get("title", "")
            if not title.strip() or len(title) > MAX_TITLE_LENGTH:
                raise ValueError("create_task needs a title of 1..200 characters")
        if self.status in _TYPED and self.type is None:
            raise ValueError(f"a {self.status} work order needs a type")
        if self.status is WorkOrderStatus.AWAITING_APPROVAL and self.approval_request_id is None:
            raise ValueError("awaiting_approval needs an approval request")
        return self


class Step(_Frozen):
    """One tool call. The tool and key come from code; the work order never chooses them."""

    id: UUID
    work_order_id: UUID
    seq: int = Field(ge=1)
    tool: str
    arguments: dict[str, Any] = Field(repr=False)
    idempotency_key: str = Field(min_length=1, max_length=MAX_DEDUPE_KEY_LENGTH)
    verifier: str
    created_at: datetime


class Plan(_Frozen):
    type: WorkOrderType
    params: dict[str, str]
    steps: tuple[Step, ...] = Field(min_length=1)


class Blocked(_Frozen):
    reason: str


class ActionReceipt(_Frozen):
    """Proof that the action ran, kept apart from verification that it worked."""

    id: UUID
    work_order_id: UUID
    step_id: UUID
    tool: str
    idempotency_key: str
    approval_request_id: UUID | None
    source: Literal["executor", "reconciled"]
    adapter: str  # "fake" for the demo adapter
    recorded_at: datetime


class WorkOrderEvent(_Frozen):
    work_order_id: UUID
    seq: int
    kind: EventKind
    from_status: WorkOrderStatus | None = None
    to_status: WorkOrderStatus | None = None
    reason: str | None = None
    detail: dict[str, str | int | bool | None] = Field(default_factory=dict)
    at: datetime
