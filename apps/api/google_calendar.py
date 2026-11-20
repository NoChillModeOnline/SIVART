"""Owner routes and loopback sign-in for Google Calendar."""

import os
import sys
from pathlib import Path
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from apps.api.auth import Budget, OwnerAccess
from apps.api.integrations import CallbackListener, build_callback_app
from apps.api.ratelimit import SlidingWindowLimiter
from packages.core.clock import utc_now
from packages.core.settings import Settings
from packages.integrations.outlook.auth import forbidden_roots, resolve_cache_dir
from packages.integrations.outlook.google import GoogleCalendarProvider, build_google_client
from packages.integrations.outlook.google_auth import (
    GOOGLE_CALLBACK_PATH,
    GoogleSignIn,
    google_persistence,
)
from packages.integrations.outlook.models import MAX_LABEL_LENGTH
from packages.integrations.outlook.store import CalendarStore

log = structlog.get_logger(__name__)


class GoogleRuntime:
    def __init__(self, settings: Settings, store: CalendarStore) -> None:
        self._settings = settings
        self._store = store
        self._http = build_google_client() if self.configured else None
        self.sign_in: GoogleSignIn | None = None
        self.provider: GoogleCalendarProvider | None = None
        self._listener: CallbackListener | None = None
        self.listener_ready = False

    @property
    def configured(self) -> bool:
        return bool(
            self._settings.google_calendar_client_id
            and self._settings.google_calendar_client_secret
        )

    async def start(self) -> None:
        secret = self._settings.google_calendar_client_secret
        if self._http is None or secret is None:
            return
        try:
            directory = resolve_cache_dir(
                self._settings.outlook_token_cache_dir,
                platform=sys.platform,
                env=os.environ,
                home=Path.home(),
                forbidden=forbidden_roots(self._settings),
            )
            self.sign_in = GoogleSignIn(
                self._settings.google_calendar_client_id,
                secret,
                self._store,
                self._http,
                google_persistence(directory),
            )
            self.provider = GoogleCalendarProvider(self._http, self.sign_in, clock=utc_now)
            listener = CallbackListener(
                build_callback_app(
                    self.sign_in,
                    ("127.0.0.1",),
                    SlidingWindowLimiter(limit=10, window_seconds=60),
                    path=GOOGLE_CALLBACK_PATH,
                ),
                8766,
            )
            self._listener = listener
            self.listener_ready = (await listener.start()).running
        except Exception as exc:
            log.warning("google.calendar_start_failed", error_type=type(exc).__name__)

    async def stop(self) -> None:
        self.listener_ready = False
        if self._listener is not None:
            await self._listener.stop()
        if self._http is not None:
            await self._http.aclose()


class GoogleStatus(BaseModel):
    configured: bool
    sign_in_available: bool


class GoogleSignInRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: Annotated[str, Field(min_length=1, max_length=MAX_LABEL_LENGTH)]


class GoogleSignInLink(BaseModel):
    authorization_url: str


def build_google_router(access: OwnerAccess, runtime: GoogleRuntime) -> APIRouter:
    router = APIRouter(
        prefix="/integrations/google", dependencies=[Depends(access.guard(Budget.RUN))]
    )

    @router.get("", response_model=GoogleStatus)
    async def status() -> GoogleStatus:
        return GoogleStatus(configured=runtime.configured, sign_in_available=runtime.listener_ready)

    @router.post("/sign-in", response_model=GoogleSignInLink)
    async def start(body: GoogleSignInRequest) -> GoogleSignInLink:
        if runtime.sign_in is None or not runtime.listener_ready:
            raise HTTPException(503, "google_sign_in_unavailable")
        label = body.label.strip()
        if not label:
            raise HTTPException(422, "invalid_input")
        try:
            return GoogleSignInLink(authorization_url=runtime.sign_in.start(label))
        except Exception:
            raise HTTPException(503, "google_sign_in_unavailable") from None

    return router
