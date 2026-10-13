"""Owner-only HTTP endpoints for reviewing and deciding approval requests.

Authentication is a static bearer token (OWNER_API_TOKEN) compared in constant time. With no
token configured the endpoints answer 503: the API is closed unless explicitly enabled.
"""

import hmac
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import SecretStr

from packages.policy.approvals import ApprovalError, ApprovalRequest, ApprovalStatus, expire_if_due
from packages.policy.gate import ActionGate
from packages.policy.models import ApprovalStore

DEFAULT_LIMIT = 50
MAX_LIMIT = 100
# ponytail: expiry is applied when reading, so open statuses are filtered in Python over the
# newest SCAN_LIMIT rows. Add a sweeper that persists EXPIRED if the table outgrows this.
SCAN_LIMIT = 500

_STORED_AS_IS = (ApprovalStatus.DENIED, ApprovalStatus.CONSUMED)
_ERROR_STATUS = {"unknown_request": 404, "not_pending": 409, "expired": 409, "not_owner": 403}

log = structlog.get_logger(__name__)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def build_approvals_router(
    *,
    gate: ActionGate,
    store: ApprovalStore,
    owner_id: str,
    owner_token: SecretStr | None,
    clock: Callable[[], datetime] = _utc_now,
) -> APIRouter:
    bearer = HTTPBearer(auto_error=False)

    async def require_owner(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> None:
        if owner_token is None:
            raise HTTPException(503, "approvals API is disabled: OWNER_API_TOKEN is not set")
        supplied = credentials.credentials if credentials is not None else ""
        expected = owner_token.get_secret_value()
        if not hmac.compare_digest(supplied.encode(), expected.encode()):
            log.warning("approvals.authentication_failed")
            raise HTTPException(
                401, "invalid or missing owner token", headers={"WWW-Authenticate": "Bearer"}
            )

    router = APIRouter(
        prefix="/approvals", tags=["approvals"], dependencies=[Depends(require_owner)]
    )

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
        if status_filter in _STORED_AS_IS:
            return await store.list_requests(status=status_filter, limit=limit)
        now = clock()
        current = [expire_if_due(r, now) for r in await store.list_requests(limit=SCAN_LIMIT)]
        matching = [r for r in current if status_filter is None or r.status is status_filter]
        return matching[:limit]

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
