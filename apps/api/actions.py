"""Owner-only endpoints that put a tool call through the gate and run what it authorizes.

Nothing here decides anything: the ActionGate authorizes, the Executor runs. Responses never
echo arguments, and failures report an error type only.
"""

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, SecretStr

from apps.api.auth import owner_guard
from apps.api.ratelimit import SlidingWindowLimiter
from apps.api.responses import respond
from packages.policy.executor import ExecutionStatus, Executor
from packages.policy.gate import ActionGate, GateKind
from packages.policy.models import AuthorizedAction
from packages.tools.calls import ToolCall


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
) -> APIRouter:
    guard = owner_guard(owner_token, failures=failures, requests=requests)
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
        """Run an approved request once, using the arguments stored (encrypted) with it."""
        outcome = await gate.authorize_stored(request_id)
        if outcome.action is None:
            status_code = 404 if outcome.reason == "unknown_request" else 409
            denied = ActionResponse(status="denied", reason=outcome.reason, request_id=request_id)
            return respond(status_code, denied)
        return await run(outcome.action)

    return router
