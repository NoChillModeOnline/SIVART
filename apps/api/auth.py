"""Owner authentication shared by every owner-only router."""

import hmac
import math
from collections.abc import Awaitable, Callable
from typing import Annotated

import structlog
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import SecretStr

from apps.api.ratelimit import SlidingWindowLimiter

log = structlog.get_logger(__name__)

_bearer = HTTPBearer(auto_error=False)


def _enforce(limiter: SlidingWindowLimiter, client: str, reason: str) -> None:
    wait = limiter.retry_after(client)
    if wait is not None:
        log.warning("owner_api.rate_limited", reason=reason)
        raise HTTPException(
            429, "rate limit exceeded", headers={"Retry-After": str(max(1, math.ceil(wait)))}
        )


def owner_guard(
    owner_token: SecretStr | None,
    *,
    failures: SlidingWindowLimiter | None = None,
    requests: SlidingWindowLimiter | None = None,
) -> Callable[[Request, HTTPAuthorizationCredentials | None], Awaitable[None]]:
    """Build a dependency that admits only requests carrying the owner's bearer token.

    No token configured means the API is disabled (503): closed unless explicitly enabled.
    `failures` locks a client out after too many bad tokens, even if the next one is right, so
    guessing cannot succeed at the limit. `requests` caps authenticated traffic; requests with
    a bad token never spend it.
    """

    async def require_owner(
        request: Request,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    ) -> None:
        if owner_token is None:
            raise HTTPException(503, "owner API is disabled: OWNER_API_TOKEN is not set")
        client = request.client.host if request.client else "unknown"
        if failures is not None:
            _enforce(failures, client, "authentication_failures")
        supplied = credentials.credentials if credentials is not None else ""
        expected = owner_token.get_secret_value()
        if not hmac.compare_digest(supplied.encode(), expected.encode()):
            log.warning("owner_api.authentication_failed")
            if failures is not None:
                failures.record(client)
            raise HTTPException(
                401, "invalid or missing owner token", headers={"WWW-Authenticate": "Bearer"}
            )
        if requests is not None:
            _enforce(requests, client, "request_budget")
            requests.record(client)

    return require_owner
