"""Owner-only HTTP endpoints for reviewing and deciding approval requests.

Authentication is a static bearer token (OWNER_API_TOKEN) compared in constant time, or the signed
session cookie the GUIs hold (with the CSRF, Host and Origin checks of `owner_guard`). With no
token configured the endpoints answer 503: the API is closed unless explicitly enabled.
"""

from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import SecretStr

from apps.api.auth import owner_guard
from apps.api.ratelimit import SlidingWindowLimiter
from apps.api.session import SessionSigner
from packages.core.clock import utc_now
from packages.policy.approvals import ApprovalError, ApprovalRequest, ApprovalStatus, expire_if_due
from packages.policy.gate import ActionGate
from packages.policy.models import ApprovalStore

DEFAULT_LIMIT = 50
MAX_LIMIT = 100

_ERROR_STATUS = {"unknown_request": 404, "not_pending": 409, "expired": 409, "not_owner": 403}


def build_approvals_router(
    *,
    gate: ActionGate,
    store: ApprovalStore,
    owner_id: str,
    owner_token: SecretStr | None,
    clock: Callable[[], datetime] = utc_now,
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
    router = APIRouter(prefix="/approvals", tags=["approvals"], dependencies=[Depends(guard)])

    async def decide(request_id: UUID, *, approve: bool) -> ApprovalRequest:
        try:
            return await gate.decide(request_id, approver=owner_id, approve=approve)
        except ApprovalError as exc:
            raise HTTPException(_ERROR_STATUS.get(exc.code, 400), exc.code) from exc

    @router.get("")
    async def list_approvals(
        status_filter: Annotated[ApprovalStatus | None, Query(alias="status")] = None,
        limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    ) -> list[ApprovalRequest]:
        await store.expire_due(clock())  # so stored statuses are current before filtering
        return await store.list_requests(status=status_filter, limit=limit)

    @router.get("/{request_id}")
    async def get_approval(request_id: UUID) -> ApprovalRequest:
        request = await store.get(request_id)
        if request is None:
            raise HTTPException(404, "unknown_request")
        return expire_if_due(request, clock())

    @router.post("/{request_id}/approve")
    async def approve_request(request_id: UUID) -> ApprovalRequest:
        return await decide(request_id, approve=True)

    @router.post("/{request_id}/deny")
    async def deny_request(request_id: UUID) -> ApprovalRequest:
        return await decide(request_id, approve=False)

    return router
