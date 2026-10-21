"""Owner-only endpoint that asks the model for a tool-call proposal and returns it for review.

It is given no gate and no executor: a proposal is only ever returned, never submitted or run.
The owner decides whether to POST it to /actions. Errors report a code, never upstream detail.
"""

from typing import Literal, Protocol

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from apps.api.auth import owner_guard
from apps.api.ratelimit import SlidingWindowLimiter
from packages.models.proposer import MAX_REQUEST_LENGTH, Proposal, ProposerError
from packages.tools.calls import InvalidCallError, ToolCall, validate_call
from packages.tools.registry import ToolRegistry

UPSTREAM_FAILURE_STATUS = 502


class Proposer(Protocol):
    async def propose(self, request: str) -> Proposal: ...


class ProposeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request: str = Field(min_length=1, max_length=MAX_REQUEST_LENGTH)


class ProposeResponse(BaseModel):
    status: Literal["proposed", "no_proposal", "invalid", "unavailable"]
    tool_call: ToolCall | None = None
    reason: str | None = None


def _respond(status_code: int, response: ProposeResponse) -> JSONResponse:
    return JSONResponse(status_code=status_code, content=response.model_dump(mode="json"))


def build_propose_router(
    *,
    proposer: Proposer,
    registry: ToolRegistry,
    owner_token: SecretStr | None,
    failures: SlidingWindowLimiter | None = None,
    requests: SlidingWindowLimiter | None = None,
) -> APIRouter:
    guard = owner_guard(owner_token, failures=failures, requests=requests)
    router = APIRouter(tags=["propose"], dependencies=[Depends(guard)])

    @router.post("/propose")
    async def propose(body: ProposeRequest) -> JSONResponse:
        """Ask the model which tool call would serve this request. Nothing is submitted."""
        try:
            proposal = await proposer.propose(body.request)
        except ProposerError as exc:
            # The body model already caps the length, so this is an upstream failure.
            unavailable = ProposeResponse(status="unavailable", reason=exc.code)
            return _respond(UPSTREAM_FAILURE_STATUS, unavailable)
        if proposal.call is None:
            return _respond(200, ProposeResponse(status="no_proposal", reason=proposal.reason))
        try:
            checked = validate_call(registry, proposal.call)
        except InvalidCallError as exc:
            return _respond(200, ProposeResponse(status="invalid", reason=exc.code))
        # Return the normalized form (defaults filled in) so it can be submitted as-is.
        call = ToolCall(
            tool=checked.spec.name,
            arguments=checked.arguments,
            idempotency_key=checked.idempotency_key,
        )
        return _respond(200, ProposeResponse(status="proposed", tool_call=call))

    return router
