"""Owner authentication: one object guards every owner-only router.

`OwnerAccess` owns the failed-authentication lockout (shared by every guard), one request budget
per `Budget`, the session signer and the Host, Origin and CSRF checks. Routers take
`access.guard(budget)`; only the login route passes `login=True` (bearer token only).
"""

import hmac
import math
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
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

RATE_WINDOW_SECONDS = 60.0
AUTH_FAILURE_LIMIT = 5  # bad tokens per client per window before a lockout
OWNER_REQUEST_LIMIT = 60  # /approvals and /actions requests per client per window
PROPOSE_REQUEST_LIMIT = 10  # /propose requests per client per window
RUN_REQUEST_LIMIT = 240  # GUI polling: /skills, /runs, /session, /status, /artifacts per window


class Budget(StrEnum):
    """The closed set of request budgets. Routes naming the same budget share one limiter."""

    OWNER = "owner"  # /approvals and /actions together
    RUN = "run"  # the GUI's run, session, work-order and voice routes
    PROPOSE = "propose"  # /propose spends model time (or money)


@dataclass(frozen=True)
class Limits:
    """One failed-authentication limiter plus one limiter per budget. No defaults, none optional."""

    failures: SlidingWindowLimiter  # bad tokens, per client, across every owner route
    budgets: dict[Budget, SlidingWindowLimiter]

    def __post_init__(self) -> None:
        if self.budgets.keys() != set(Budget):  # fail at wiring, not on the first request
            raise ValueError("Limits needs exactly one limiter per Budget")

    @classmethod
    def of(
        cls,
        *,
        failures: int,
        owner: int,
        run: int,
        propose: int,
        window_seconds: float = RATE_WINDOW_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> "Limits":
        def limiter(limit: int) -> SlidingWindowLimiter:
            return SlidingWindowLimiter(limit=limit, window_seconds=window_seconds, clock=clock)

        return cls(
            failures=limiter(failures),
            budgets={
                Budget.OWNER: limiter(owner),
                Budget.RUN: limiter(run),
                Budget.PROPOSE: limiter(propose),
            },
        )

    @classmethod
    def standard(cls) -> "Limits":
        return cls.of(
            failures=AUTH_FAILURE_LIMIT,
            owner=OWNER_REQUEST_LIMIT,
            run=RUN_REQUEST_LIMIT,
            propose=PROPOSE_REQUEST_LIMIT,
        )


def _host_of(value: str) -> str | None:
    return urlsplit(f"//{value}").hostname


def _enforce(limiter: SlidingWindowLimiter, client: str, reason: str) -> None:
    wait = limiter.retry_after(client)
    if wait is not None:
        log.warning("owner_api.rate_limited", reason=reason)
        raise HTTPException(
            429, "rate limit exceeded", headers={"Retry-After": str(max(1, math.ceil(wait)))}
        )


class OwnerGuard:
    """The FastAPI dependency for one route group. `budget` and `login` are readable by tests."""

    def __init__(self, access: "OwnerAccess", budget: Budget, login: bool) -> None:
        self._access = access
        self.budget = budget
        self.login = login

    async def __call__(
        self,
        request: Request,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    ) -> None:
        self._access.admit(request, credentials, self.budget, login=self.login)


class OwnerAccess:
    """Build once in `create_app`. `limits` is required, so a limiter can never be forgotten.

    No token configured means the API is disabled (503): closed unless explicitly enabled.
    The failure limiter locks a client out after too many bad tokens, even if the next one is
    right, so guessing cannot succeed at the limit. Budgets cap authenticated traffic; requests
    with bad credentials never spend them.

    A browser session cookie is accepted when no bearer token is sent (not on login). Cookie
    requests must come to an allowed Host (DNS rebinding), writes must carry the CSRF header, and
    any Origin must be an allowed host. Bearer clients are unaffected: a page cannot read the token.
    """

    def __init__(
        self,
        *,
        token: SecretStr | None,
        session_ttl: timedelta,
        allowed_hosts: Sequence[str],
        clock: Callable[[], datetime],
        limits: Limits,
    ) -> None:
        self._token = token
        self._allowed_hosts = tuple(allowed_hosts)
        self._limits = limits
        self._sessions = (
            SessionSigner(token, ttl=session_ttl, clock=clock) if token is not None else None
        )

    @classmethod
    def build(
        cls,
        token: SecretStr | None,
        session_ttl: timedelta,
        allowed_hosts: Sequence[str],
        clock: Callable[[], datetime],
        limits: Limits,
    ) -> "OwnerAccess":
        return cls(
            token=token,
            session_ttl=session_ttl,
            allowed_hosts=allowed_hosts,
            clock=clock,
            limits=limits,
        )

    @classmethod
    def unlimited(
        cls,
        token: SecretStr | None,
        session_ttl: timedelta,
        allowed_hosts: Sequence[str],
        clock: Callable[[], datetime],
    ) -> "OwnerAccess":
        """For tests that do not care about limits only; production wiring must use `build`."""
        huge = 10**9
        limits = Limits.of(failures=huge, owner=huge, run=huge, propose=huge)
        return cls.build(token, session_ttl, allowed_hosts, clock, limits)

    @property
    def sessions(self) -> SessionSigner:
        """For the login router to issue and revoke cookies. Absent without an owner token."""
        if self._sessions is None:
            raise RuntimeError("no owner token is configured")
        return self._sessions

    def guard(self, budget: Budget, *, login: bool = False) -> OwnerGuard:
        """The dependency for a route. `login=True` accepts the bearer token only."""
        return OwnerGuard(self, budget, login)

    def admit(
        self,
        request: Request,
        credentials: HTTPAuthorizationCredentials | None,
        budget: Budget,
        *,
        login: bool,
    ) -> None:
        if self._token is None:
            raise HTTPException(503, "owner API is disabled: OWNER_API_TOKEN is not set")
        client = request.client.host if request.client else "unknown"
        _enforce(self._limits.failures, client, "authentication_failures")
        if credentials is None and not login and self._sessions is not None:
            cookie = request.cookies.get(SESSION_COOKIE)
            if cookie is not None:
                self._check_cookie(request, self._sessions, cookie)
                self._spend(budget, client)
                return
        if credentials is None:
            # Nothing was presented, so nothing was guessed: it must not count toward the lockout
            # (the login page probes for a session before anyone signs in).
            raise HTTPException(
                401, "invalid or missing owner token", headers={"WWW-Authenticate": "Bearer"}
            )
        supplied = credentials.credentials
        expected = self._token.get_secret_value()
        if not hmac.compare_digest(supplied.encode(), expected.encode()):
            log.warning("owner_api.authentication_failed")
            self._limits.failures.record(client)
            raise HTTPException(
                401, "invalid or missing owner token", headers={"WWW-Authenticate": "Bearer"}
            )
        self._spend(budget, client)

    def _spend(self, budget: Budget, client: str) -> None:
        limiter = self._limits.budgets[budget]
        _enforce(limiter, client, "request_budget")
        limiter.record(client)

    def _check_cookie(self, request: Request, signer: SessionSigner, cookie: str) -> None:
        if not signer.valid(cookie):
            # Not counted toward the lockout: a signed value cannot be guessed, and a stale
            # cookie (expired, signed out, restarted API) must not lock the owner out.
            log.warning("owner_api.session_rejected")
            raise HTTPException(401, "invalid or expired session")
        if _host_of(request.headers.get("host", "")) not in self._allowed_hosts:
            raise HTTPException(403, "host not allowed")
        origin = request.headers.get("origin")
        if origin is not None and _host_of(origin.split("://", 1)[-1]) not in self._allowed_hosts:
            raise HTTPException(403, "origin not allowed")
        if request.method not in _SAFE_METHODS and request.headers.get(CSRF_HEADER) != "1":
            raise HTTPException(403, "missing CSRF header")
