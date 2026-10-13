"""Owner authentication shared by every owner-only router."""

import hmac
from collections.abc import Awaitable, Callable
from typing import Annotated

import structlog
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import SecretStr

log = structlog.get_logger(__name__)

_bearer = HTTPBearer(auto_error=False)


def owner_guard(
    owner_token: SecretStr | None,
) -> Callable[[HTTPAuthorizationCredentials | None], Awaitable[None]]:
    """Build a dependency that admits only requests carrying the owner's bearer token.

    No token configured means the API is disabled (503): closed unless explicitly enabled.
    """

    async def require_owner(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    ) -> None:
        if owner_token is None:
            raise HTTPException(503, "owner API is disabled: OWNER_API_TOKEN is not set")
        supplied = credentials.credentials if credentials is not None else ""
        expected = owner_token.get_secret_value()
        if not hmac.compare_digest(supplied.encode(), expected.encode()):
            log.warning("owner_api.authentication_failed")
            raise HTTPException(
                401, "invalid or missing owner token", headers={"WWW-Authenticate": "Bearer"}
            )

    return require_owner
