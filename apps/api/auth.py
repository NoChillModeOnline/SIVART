"""Owner authentication shared by every owner-only router."""

import hmac
import math
from collections.abc import Awaitable, Callable, Sequence
from typing import Annotated
from urllib.parse import urlsplit

import structlog
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import SecretStr

from apps.api.ratelimit import SlidingWindowLimiter
from apps.api.session import CSRF_HEADER, SESSION_COOKIE, SessionSigner

log = structlog.get_logger(__name__)

_bearer = HTTPBearer(auto_error=False)
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _host_of(value: str) -> str | None:
    return urlsplit(f"//{value}").hostname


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
    sessions: SessionSigner | None = None,
    allowed_hosts: Sequence[str] = (),
) -> Callable[[Request, HTTPAuthorizationCredentials | None], Awaitable[None]]:
    """Build a dependency that admits only requests carrying the owner's bearer token.

    No token configured means the API is disabled (503): closed unless explicitly enabled.
    `failures` locks a client out after too many bad tokens, even if the next one is right, so
    guessing cannot succeed at the limit. `requests` caps authenticated traffic; requests with
    a bad token never spend it.

    With `sessions`, a browser session cookie is accepted when no bearer token is sent. Cookie
    requests must come to an allowed Host (DNS rebinding), writes must carry the CSRF header, and
    any Origin must be an allowed host. Bearer clients are unaffected: a page cannot read the token.
    """

    def admit_cookie(request: Request, signer: SessionSigner, cookie: str, client: str) -> None:
        if not signer.valid(cookie):
            # Not counted toward the lockout: a signed value cannot be guessed, and a stale
            # cookie (expired, signed out, restarted API) must not lock the owner out.
            log.warning("owner_api.session_rejected")
            raise HTTPException(401, "invalid or expired session")
        if _host_of(request.headers.get("host", "")) not in allowed_hosts:
            raise HTTPException(403, "host not allowed")
        origin = request.headers.get("origin")
        if origin is not None and _host_of(origin.split("://", 1)[-1]) not in allowed_hosts:
            raise HTTPException(403, "origin not allowed")
        if request.method not in _SAFE_METHODS and request.headers.get(CSRF_HEADER) != "1":
            raise HTTPException(403, "missing CSRF header")
        if requests is not None:
            _enforce(requests, client, "request_budget")
            requests.record(client)

    async def require_owner(
        request: Request,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    ) -> None:
        if owner_token is None:
            raise HTTPException(503, "owner API is disabled: OWNER_API_TOKEN is not set")
        client = request.client.host if request.client else "unknown"
        if failures is not None:
            _enforce(failures, client, "authentication_failures")
        if credentials is None and sessions is not None:
            cookie = request.cookies.get(SESSION_COOKIE)
            if cookie is not None:
                admit_cookie(request, sessions, cookie, client)
                return
        if credentials is None:
            # Nothing was presented, so nothing was guessed: it must not count toward the lockout
            # (the login page probes for a session before anyone signs in).
            raise HTTPException(
                401, "invalid or missing owner token", headers={"WWW-Authenticate": "Bearer"}
            )
        supplied = credentials.credentials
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
