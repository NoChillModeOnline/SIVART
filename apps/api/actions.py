"""Owner-only endpoints that put a tool call through the gate and run what it authorizes.

Nothing here decides anything: the ActionGate authorizes, the Executor runs. Responses never
echo arguments, and failures report an error type only.
"""

from collections.abc import Awaitable, Callable, Sequence
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, SecretStr

from apps.api.auth import owner_guard
from apps.api.ratelimit import SlidingWindowLimiter
from apps.api.responses import respond
from apps.api.session import SessionSigner
from packages.orchestrator.store import WorkOrderStore
from packages.policy.executor import ExecutionStatus, Executor
from packages.policy.gate import ActionGate, GateKind
from packages.policy.models import ApprovalStore, AuthorizedAction
from packages.tools.calls import ToolCall


def work_order_approval_check(
    store: WorkOrderStore, approvals: ApprovalStore
) -> Callable[[UUID], Awaitable[bool]]:
    """An approval belongs to a work order if it is linked, or matches a planned step.

    Steps are stored before the gate is called, so the step match covers a crash between
    `gate.submit` and writing the link. An unknown approval id is not a work-order approval.
    """

    async def check(request_id: UUID) -> bool:
        if await store.approval_is_linked(request_id):
            return True
        request = await approvals.get(request_id)
        return request is not None and await store.has_step(request.tool, request.idempotency_key)

    return check


class ActionResponse(BaseModel):
    status: Literal["executed", "pending_approval", "denied", "failed"]
    reason: str | None = None
    request_id: UUID | None = None
    output: dict[str, Any] | None = None


def build_actions_router(
    *,
    gate: ActionGate,
    executor: Executor,
    owner_id: str,
    owner_token: SecretStr | None,
    failures: SlidingWindowLimiter | None = None,
    requests: SlidingWindowLimiter | None = None,
    sessions: SessionSigner | None = None,
    allowed_hosts: Sequence[str] = (),
    is_work_order_approval: Callable[[UUID], Awaitable[bool]] | None = None,
) -> APIRouter:
    guard = owner_guard(
        owner_token,
        failures=failures,
        requests=requests,
        sessions=sessions,
        allowed_hosts=allowed_hosts,
    )
    router = APIRouter(tags=["actions"], dependencies=[Depends(guard)])

    async def run(action: AuthorizedAction) -> JSONResponse:
        result = await executor.execute(action)
        if result.status is ExecutionStatus.SUCCEEDED:
            executed = ActionResponse(
                status="executed", request_id=action.request_id, output=result.output
            )
            return respond(200, executed)
        if action.request_id is not None:
            await gate.mark_failed(action.request_id)
        status_code = 502 if result.status is ExecutionStatus.FAILED else 500
        return respond(status_code, ActionResponse(status="failed", reason=result.reason))

    @router.post("/actions")
    async def submit_action(call: ToolCall) -> JSONResponse:
        """Propose a tool call. Runs it if policy allows, parks it if it needs approval."""
        outcome = await gate.submit(call, requested_by=owner_id)
        if outcome.kind is GateKind.PENDING and outcome.request is not None:
            pending = ActionResponse(
                status="pending_approval", reason=outcome.reason, request_id=outcome.request.id
            )
            return respond(202, pending)
        if outcome.action is None:
            return respond(403, ActionResponse(status="denied", reason=outcome.reason))
        return await run(outcome.action)

    @router.post("/approvals/{request_id}/execute")
    async def execute_approved(request_id: UUID) -> JSONResponse:
        """Run an approved request once, using the arguments stored (encrypted) with it.

        409 `work_order_approval`: an approval parked by a work order is spent only through
        /workorders/{id}/execute, so the receipt and verification are never skipped.
        """
        if is_work_order_approval is not None and await is_work_order_approval(request_id):
            refused = ActionResponse(
                status="denied", reason="work_order_approval", request_id=request_id
            )
            return respond(409, refused)
        outcome = await gate.authorize_stored(request_id)
        if outcome.action is None:
            status_code = 404 if outcome.reason == "unknown_request" else 409
            denied = ActionResponse(status="denied", reason=outcome.reason, request_id=request_id)
            return respond(status_code, denied)
        return await run(outcome.action)

    return router
