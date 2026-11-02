"""Exchange the owner token for a browser session cookie. The token never reaches page storage."""

from collections.abc import Callable, Sequence
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import SecretStr

from apps.api.auth import owner_guard
from apps.api.ratelimit import SlidingWindowLimiter
from apps.api.session import SESSION_COOKIE, SessionSigner
from packages.core.clock import utc_now


def build_session_router(
    owner_token: SecretStr | None,
    signer: SessionSigner | None,
    *,
    allowed_hosts: Sequence[str] = (),
    failures: SlidingWindowLimiter | None = None,
    requests: SlidingWindowLimiter | None = None,
    clock: Callable[[], datetime] = utc_now,
    secure_cookie: bool = False,  # the local GUI is served over plain http on 127.0.0.1
) -> APIRouter:
    router = APIRouter(prefix="/session", tags=["session"])
    # Logging in takes the bearer token only; checking a session accepts the cookie as well.
    login_guard = owner_guard(owner_token, failures=failures, requests=requests)
    session_guard = owner_guard(
        owner_token,
        failures=failures,
        requests=requests,
        sessions=signer,
        allowed_hosts=allowed_hosts,
    )

    @router.post("", dependencies=[Depends(login_guard)])
    async def login(response: Response) -> dict[str, str]:
        if signer is None:  # unreachable: the guard answers 503 without a token
            raise HTTPException(503, "owner API is disabled")
        value, expires_at = signer.issue()
        response.set_cookie(
            SESSION_COOKIE,
            value,
            max_age=int((expires_at - clock()).total_seconds()),
            httponly=True,
            samesite="strict",
            secure=secure_cookie,
            path="/",
        )
        return {"expires_at": expires_at.isoformat()}

    @router.get("", dependencies=[Depends(session_guard)])
    async def whoami() -> dict[str, bool]:
        return {"authenticated": True}

    @router.delete("")
    async def logout(response: Response) -> dict[str, bool]:
        response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="strict")
        return {"authenticated": False}

    return router
