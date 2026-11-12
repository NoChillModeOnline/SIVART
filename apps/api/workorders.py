"""Owner-only endpoints for signals and work orders.

Nothing here decides anything: the planner picks the tool, the ActionGate authorizes, the Executor
runs and a verifier reads the effect back (see packages.orchestrator.service). Responses never
carry tool arguments, idempotency keys, sealed data or exception messages; failures are reason
codes. One intentional exception: `WorkOrderSummary.title` is the owner-typed title, the same
string as the step's argument. It is limited to that field.
Approving is done through the existing /approvals/{id}/approve route.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from apps.api.auth import owner_guard
from apps.api.ratelimit import SlidingWindowLimiter
from apps.api.responses import respond
from apps.api.session import SessionSigner
from packages.orchestrator.intake import InvalidSignalError
from packages.orchestrator.models import (
    MAX_SIGNAL_LENGTH,
    EventKind,
    WorkOrder,
    WorkOrderEvent,
    WorkOrderStatus,
    WorkOrderType,
)
from packages.orchestrator.service import OrchestratorError, OrchestratorService, WorkOrderBundle
from packages.policy.approvals import ApprovalStatus

DEFAULT_LIMIT = 50
MAX_LIMIT = 100


class SignalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The real cap is MAX_SIGNAL_LENGTH, checked after normalization (422 `signal_too_long`) so the
    # route and the service share it. This wider bound only stops a huge body from being
    # normalized at all.
    text: str = Field(min_length=1, max_length=MAX_SIGNAL_LENGTH * 4)
    dedupe_key: str | None = Field(default=None, max_length=128)


class ApprovalInfo(BaseModel):
    request_id: UUID
    status: ApprovalStatus
    expires_at: datetime


class ReceiptView(BaseModel):
    id: UUID
    tool: str
    source: str  # "executor" | "reconciled"
    adapter: str  # "fake" for the demo adapter
    recorded_at: datetime


class VerificationView(BaseModel):
    verifier: str
    status: str  # "passed" | "failed" | "inconclusive"
    reason: str
    checked_at: datetime
    evidence: dict[str, str | int | float | bool | None]


class StepView(BaseModel):
    seq: int
    tool: str
    verifier: str


class HistoryEvent(BaseModel):
    seq: int
    kind: EventKind
    from_status: WorkOrderStatus | None
    to_status: WorkOrderStatus | None
    reason: str | None
    detail: dict[str, str | int | bool | None]
    at: datetime


class WorkOrderSummary(BaseModel):
    id: UUID
    type: WorkOrderType | None
    status: WorkOrderStatus
    reason: str | None
    title: str | None
    approval_request_id: UUID | None
    created_at: datetime
    updated_at: datetime


class WorkOrderDetail(WorkOrderSummary):
    approval: ApprovalInfo | None
    steps: list[StepView]
    history: list[HistoryEvent]
    receipt: ReceiptView | None  # the action that ran, kept apart from its verification
    verification: VerificationView | None


def _summary(order: WorkOrder) -> WorkOrderSummary:
    return WorkOrderSummary(
        id=order.id,
        type=order.type,
        status=order.status,
        reason=order.reason,
        # Intentional exception to "no tool arguments": the owner's own title text, nothing else.
        title=order.params.get("title"),
        approval_request_id=order.approval_request_id,
        created_at=order.created_at,
        updated_at=order.updated_at,
    )


def _event(event: WorkOrderEvent) -> HistoryEvent:
    return HistoryEvent(
        seq=event.seq,
        kind=event.kind,
        from_status=event.from_status,
        to_status=event.to_status,
        reason=event.reason,
        detail=event.detail,
        at=event.at,
    )


def _detail(bundle: WorkOrderBundle) -> WorkOrderDetail:
    approval, receipt, verification = bundle.approval, bundle.receipt, bundle.verification
    return WorkOrderDetail(
        **_summary(bundle.work_order).model_dump(),
        approval=None
        if approval is None
        else ApprovalInfo(
            request_id=approval.id, status=approval.status, expires_at=approval.expires_at
        ),
        steps=[StepView(seq=s.seq, tool=s.tool, verifier=s.verifier) for s in bundle.steps],
        history=[_event(e) for e in bundle.events],
        receipt=None
        if receipt is None
        else ReceiptView(
            id=receipt.id,
            tool=receipt.tool,
            source=receipt.source,
            adapter=receipt.adapter,
            recorded_at=receipt.recorded_at,
        ),
        verification=None
        if verification is None
        else VerificationView(
            verifier=verification.verifier,
            status=verification.status.value,
            reason=verification.reason,
            checked_at=verification.checked_at,
            evidence=verification.evidence,
        ),
    )


def build_workorders_router(
    *,
    service: OrchestratorService,
    owner_token: SecretStr | None,
    failures: SlidingWindowLimiter | None = None,
    requests: SlidingWindowLimiter | None = None,
    sessions: SessionSigner | None = None,
    allowed_hosts: Sequence[str] = (),
) -> APIRouter:
    guard = owner_guard(
        owner_token,
        failures=failures,
        requests=requests,
        sessions=sessions,
        allowed_hosts=allowed_hosts,
    )
    router = APIRouter(tags=["workorders"], dependencies=[Depends(guard)])

    async def view(work_order_id: UUID) -> WorkOrderDetail:
        bundle = await service.bundle(work_order_id)
        if bundle is None:
            raise HTTPException(404, "unknown_work_order")
        return _detail(bundle)

    @router.post("/signals")
    async def submit_signal(body: SignalRequest) -> JSONResponse:
        """201 with a new work order, 200 with the existing one for a duplicate signal.

        422: `empty_signal`, `signal_too_long`, `dedupe_key_too_long`. 409 `dedupe_conflict`: the
        dedupe key already belongs to a different request text.
        """
        try:
            order, created = await service.submit_signal(body.text, dedupe_key=body.dedupe_key)
        except InvalidSignalError as exc:
            raise HTTPException(422, exc.code) from exc
        except OrchestratorError as exc:
            raise HTTPException(409, exc.code) from exc
        return respond(201 if created else 200, await view(order.id))

    @router.get("/workorders")
    async def list_work_orders(
        status_filter: Annotated[WorkOrderStatus | None, Query(alias="status")] = None,
        limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    ) -> list[WorkOrderSummary]:
        return [_summary(o) for o in await service.list_work_orders(limit, status_filter)]

    @router.get("/workorders/{work_order_id}")
    async def get_work_order(work_order_id: UUID) -> WorkOrderDetail:
        return await view(work_order_id)

    async def act(work_order_id: UUID, action: str) -> WorkOrderDetail:
        run = {
            "execute": service.execute,
            "cancel": service.cancel,
            "reconcile": service.reconcile,
        }[action]
        try:
            await run(work_order_id)
        except OrchestratorError as exc:
            raise HTTPException(404 if exc.code == "unknown_work_order" else 409, exc.code) from exc
        return await view(work_order_id)

    @router.post("/workorders/{work_order_id}/execute")
    async def execute(work_order_id: UUID) -> WorkOrderDetail:
        """Run the approved step, then verify it. 200 whatever the outcome; read `status`."""
        return await act(work_order_id, "execute")

    @router.post("/workorders/{work_order_id}/cancel")
    async def cancel(work_order_id: UUID) -> WorkOrderDetail:
        return await act(work_order_id, "cancel")

    @router.post("/workorders/{work_order_id}/reconcile")
    async def reconcile(work_order_id: UUID) -> WorkOrderDetail:
        """Settle an interrupted action by read-back. Never resends."""
        return await act(work_order_id, "reconcile")

    return router
