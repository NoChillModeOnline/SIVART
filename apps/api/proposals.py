"""Owner-only endpoints for the tool calls skill runs proposed (ADR 0009).

A proposal meets the ActionGate here and nowhere else. Approving one submits its call to the gate,
which parks an ordinary approval request, and records the owner's approval on that request; the
owner then runs it with POST /approvals/{id}/execute, exactly like any approved call. Rejecting
one creates no approval request at all. Responses carry reason codes, never arguments.
"""

import contextlib
from collections.abc import Callable
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from apps.api.auth import Budget, OwnerAccess
from packages.core.clock import utc_now
from packages.policy.approvals import ApprovalError, ApprovalRequest, ApprovalStatus
from packages.policy.crypto import ArgumentCipher, UnreadableArgumentsError
from packages.policy.gate import ActionGate, GateKind
from packages.runs import proposals
from packages.runs.proposals import Proposal, ProposalError, ProposalStatus, ProposalStore
from packages.tools.calls import InvalidCallError, ToolCall, validate_call
from packages.tools.registry import ToolRegistry

DEFAULT_LIMIT = 50
MAX_LIMIT = 100


def _refuse(code: str) -> HTTPException:
    return HTTPException(404 if code == "unknown_proposal" else 409, code)


def build_proposals_router(
    *,
    access: OwnerAccess,
    store: ProposalStore,
    gate: ActionGate,
    registry: ToolRegistry,
    cipher: ArgumentCipher | None,
    owner_id: str,
    clock: Callable[[], datetime] = utc_now,
) -> APIRouter:
    """`registry` is the gate's own: a proposal is re-validated against what the gate will run."""
    guard = access.guard(Budget.OWNER)
    router = APIRouter(prefix="/proposals", tags=["proposals"], dependencies=[Depends(guard)])

    async def current(proposal_id: UUID) -> Proposal:
        """The stored proposal, with `expired` persisted first if its lifetime has run out."""
        stored = await store.get(proposal_id)
        if stored is None:
            raise _refuse("unknown_proposal")
        lapsed = proposals.expire_if_due(stored, clock())
        if lapsed.status is not stored.status:
            await store.transition(lapsed, expected=stored.status)
            refreshed = await store.get(proposal_id)
            return refreshed if refreshed is not None else lapsed
        return stored

    def checked(proposal: Proposal) -> ToolCall:
        """The proposed call, decrypted and re-validated; it must still be what the owner saw."""
        if proposal.status is ProposalStatus.EXPIRED:
            raise _refuse("expired")
        if proposal.status is not ProposalStatus.PROPOSED:
            raise _refuse("not_proposed")
        if cipher is None or proposal.sealed_arguments is None:
            raise _refuse("arguments_unavailable")
        try:
            arguments = cipher.open(proposal.sealed_arguments)
        except UnreadableArgumentsError:
            raise _refuse("arguments_unreadable") from None
        call = ToolCall(
            tool=proposal.tool, arguments=arguments, idempotency_key=proposal.idempotency_key
        )
        try:
            validated = validate_call(registry, call)
        except InvalidCallError as exc:
            # unknown_tool: e.g. OBSIDIAN_VAULT is no longer set. The proposal stays proposed.
            raise _refuse("tool_unavailable" if exc.code == "unknown_tool" else exc.code) from None
        if validated.fingerprint != proposal.fingerprint:
            raise _refuse("fingerprint_mismatch")
        return call

    async def parked_request(call: ToolCall, proposal: Proposal) -> ApprovalRequest:
        """The gate's pending approval request for the call. The gate validates and audits it."""
        outcome = await gate.submit(call, requested_by=f"run:{proposal.run_id}")
        if outcome.kind is GateKind.AUTHORIZED:
            # Proposals are approval-gated tools only. An authorized action is never run from
            # here: nothing that skips the owner's approval may come out of a proposal.
            raise _refuse("unexpected_authorization")
        if outcome.request is None:
            raise _refuse(outcome.reason)
        if outcome.request.status is not ApprovalStatus.PENDING:
            raise _refuse("not_pending")
        return outcome.request

    @router.get("")
    async def list_proposals(
        status_filter: Annotated[ProposalStatus | None, Query(alias="status")] = None,
        limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    ) -> list[Proposal]:
        await store.expire_due(clock())  # so stored statuses are current before filtering
        return await store.list_proposals(status=status_filter, limit=limit)

    @router.get("/{proposal_id}")
    async def get_proposal(proposal_id: UUID) -> Proposal:
        return await current(proposal_id)

    @router.post("/{proposal_id}/approve")
    async def approve_proposal(proposal_id: UUID) -> Proposal:
        """Approve: the gate parks the call and records the owner's approval. Nothing runs yet.

        The proposal is bound to the pending request before the request is approved, so an
        approved request always has an approved proposal behind it. If the proposal was decided
        elsewhere meanwhile, the still-pending request is denied and nothing can run.
        """
        proposal = await current(proposal_id)
        call = checked(proposal)
        request = await parked_request(call, proposal)
        try:
            approved = proposals.approve(proposal, request_id=request.id, now=clock())
        except ProposalError as exc:
            raise _refuse(exc.code) from None
        if not await store.transition(approved, expected=ProposalStatus.PROPOSED):
            with contextlib.suppress(ApprovalError):
                await gate.decide(request.id, approver=owner_id, approve=False)
            raise _refuse("not_proposed")
        try:
            await gate.decide(request.id, approver=owner_id, approve=True)
        except ApprovalError as exc:
            # The proposal is approved but its request was not (it expired, say). The request
            # stays the gate's own; nothing runs without an approved request.
            raise _refuse(exc.code) from None
        return approved

    @router.post("/{proposal_id}/reject")
    async def reject_proposal(proposal_id: UUID) -> Proposal:
        proposal = await current(proposal_id)
        try:
            rejected = proposals.reject(proposal, now=clock())
        except ProposalError as exc:
            raise _refuse(exc.code) from None
        if not await store.transition(rejected, expected=ProposalStatus.PROPOSED):
            raise _refuse("not_proposed")
        return rejected

    return router
