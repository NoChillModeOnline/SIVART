"""Everything the calendar needs at runtime, built once per API process (ADR 0007).

`CalendarRuntime` owns the token stores, the two providers' sign-ins and their loopback callback
listeners, the optional iCloud store, and the resolver that gives `calendar.fetch_month` the
provider for a connection. It is built even when nothing is configured, so the routes can say what
is missing; it touches the network and the disk only when used. A provider that is not configured
is never replaced by sample data: its connections report `unavailable`.
"""

import asyncio
import os
import sys
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal
from uuid import UUID

import httpx
import structlog
from msal_extensions.persistence import BasePersistence  # pyright: ignore[reportMissingTypeStubs]

from apps.api.calendar_callback import CallbackListener, ListenerStatus, build_callback_app
from apps.api.ratelimit import SlidingWindowLimiter
from packages.calendar.auth.google import GOOGLE_CALLBACK_PATH, GoogleSignIn
from packages.calendar.auth.microsoft import (
    LazyMsalClient,
    MicrosoftSetup,
    MicrosoftSignIn,
    MsalClient,
    MsalTokenCache,
    MsalTokenSource,
    build_msal_client,
    microsoft_setup,
    scopes_for,
)
from packages.calendar.auth.signins import PendingSignIns, SignInAttempts
from packages.calendar.auth.tokens import (
    RefreshTokenVault,
    TokenCacheLocationError,
    TokenCacheStatus,
    forbidden_roots,
    open_persistence,
    platform_persistence,
    resolve_cache_dir,
)
from packages.calendar.models import AccountKind, Connection, ConnectionStatus
from packages.calendar.provider import CalendarProvider
from packages.calendar.providers._wire import build_client
from packages.calendar.providers.demo import DemoCalendarProvider
from packages.calendar.providers.google import GoogleCalendarProvider
from packages.calendar.providers.graph import GraphCalendarProvider
from packages.calendar.providers.icloud import ICloudCalendarProvider
from packages.calendar.store import CalendarStore
from packages.core.settings import OUTLOOK_CALLBACK_PATH, Settings

log = structlog.get_logger(__name__)

CALLBACK_FAILURE_LIMIT = 10  # failed callbacks per client per window before a 429
CALLBACK_WINDOW_SECONDS = 300.0
GOOGLE_CALLBACK_PORT = 8766
GOOGLE_TOKENS_FILE = "google-calendar.tokens"
Closer = Callable[[], Awaitable[None]]


def _real_msal(client_id: str, authority: str, cache: MsalTokenCache) -> MsalClient:
    return build_msal_client(client_id=client_id, authority=authority, cache=cache)


@dataclass(frozen=True)
class CalendarFactories:
    """What touches the outside world, so tests can replace it. Production uses the defaults."""

    persistence: Callable[[str], BasePersistence] = platform_persistence
    msal: Callable[[str, str, MsalTokenCache], MsalClient] = _real_msal
    http: Callable[[], httpx.AsyncClient] = build_client
    google_port: int = GOOGLE_CALLBACK_PORT


@dataclass(frozen=True)
class ProviderState:
    """What the owner sees about one provider: configured, can sign in, how tokens are kept."""

    configured: bool
    listener: ListenerStatus
    tokens: TokenCacheStatus | None
    steps: tuple[str, ...] = ()

    @property
    def available(self) -> bool:
        return self.configured and self.listener.running


async def _nothing() -> None:
    return None


@dataclass
class CalendarRuntime:
    settings: Settings
    store: CalendarStore
    clock: Callable[[], datetime]
    factories: CalendarFactories = field(default_factory=CalendarFactories)
    pending: PendingSignIns = field(init=False)
    attempts: SignInAttempts = field(init=False)
    microsoft: MicrosoftSignIn | None = field(init=False, default=None)
    google: GoogleSignIn | None = field(init=False, default=None)
    icloud: ICloudCalendarProvider | None = field(init=False, default=None)
    demo: DemoCalendarProvider = field(init=False)
    microsoft_setup: MicrosoftSetup = field(init=False)
    _graph: GraphCalendarProvider | None = field(init=False, default=None)
    _google_provider: GoogleCalendarProvider | None = field(init=False, default=None)
    _msal_cache: MsalTokenCache | None = field(init=False, default=None)
    _vault: RefreshTokenVault | None = field(init=False, default=None)
    _lock: threading.Lock = field(init=False, default_factory=threading.Lock)
    _http: httpx.AsyncClient | None = field(init=False, default=None)
    _listeners: dict[str, ListenerStatus] = field(
        init=False, default_factory=lambda: dict[str, ListenerStatus]()
    )

    def __post_init__(self) -> None:
        self.pending = PendingSignIns(self.clock)
        self.attempts = SignInAttempts(self.clock)
        self.demo = DemoCalendarProvider(self.clock)
        self.microsoft_setup = microsoft_setup(self.settings)
        if self.settings.icloud_outlook_store_id and sys.platform == "win32":
            self.icloud = ICloudCalendarProvider(self.settings.icloud_outlook_store_id)
        if self.microsoft_setup.configured or self.google_configured:
            self._http = self.factories.http()
        self._build_microsoft()

    # --- token storage (built on first use: it makes a folder) ------------------------------

    def _token_dir(self) -> Path | None:
        try:
            return resolve_cache_dir(
                self.settings.outlook_token_cache_dir,
                platform=sys.platform,
                env=os.environ,
                home=Path.home(),
                forbidden=forbidden_roots(self.settings),
            )
        except TokenCacheLocationError:
            log.warning("calendar.token_location_refused")
            return None

    def msal_cache(self) -> MsalTokenCache:
        with self._lock:
            if self._msal_cache is None:
                directory = self._token_dir()
                self._msal_cache = (
                    MsalTokenCache.in_memory()
                    if directory is None
                    else MsalTokenCache.build(
                        directory, persistence_factory=self.factories.persistence
                    )
                )
            return self._msal_cache

    def google_vault(self) -> RefreshTokenVault:
        with self._lock:
            if self._vault is None:
                directory = self._token_dir()
                persistence = (
                    None
                    if directory is None
                    else open_persistence(directory, GOOGLE_TOKENS_FILE, self.factories.persistence)
                )
                self._vault = RefreshTokenVault(persistence)
            return self._vault

    # --- providers ---------------------------------------------------------------------------

    @property
    def google_configured(self) -> bool:
        secret = self.settings.google_calendar_client_secret
        return bool(self.settings.google_calendar_client_id.strip() and secret is not None)

    def _build_microsoft(self) -> None:
        client_id = self.settings.outlook_client_id_checked
        authority = self.settings.outlook_authority_checked
        redirect = self.settings.outlook_redirect_uri_checked
        if self._http is None or client_id is None or authority is None or redirect is None:
            return
        client = LazyMsalClient(
            lambda: self.factories.msal(client_id, authority, self.msal_cache())
        )
        scopes = scopes_for(self.settings)
        self.microsoft = MicrosoftSignIn(
            client=client,
            store=self.store,
            pending=self.pending,
            attempts=self.attempts,
            redirect_uri=redirect,
            clock=self.clock,
            scopes=scopes,
        )
        self._graph = GraphCalendarProvider(
            self._http,
            MsalTokenSource(client, self.store, scopes),
            shared_mailboxes=self.settings.outlook_shared_mailbox_list,
            kind_of=self._kind_of,
        )

    async def _kind_of(self, connection_id: UUID) -> AccountKind | None:
        connection = await self.store.get_connection(connection_id)
        return None if connection is None else connection.kind

    def _build_google(self) -> None:
        secret = self.settings.google_calendar_client_secret
        if self._http is None or secret is None or not self.google_configured:
            return
        port = self.factories.google_port
        self.google = GoogleSignIn(
            client_id=self.settings.google_calendar_client_id.strip(),
            client_secret=secret,
            store=self.store,
            http=self._http,
            vault=self.google_vault(),
            pending=self.pending,
            attempts=self.attempts,
            redirect_uri=f"http://127.0.0.1:{port}{GOOGLE_CALLBACK_PATH}",
            clock=self.clock,
        )
        self._google_provider = GoogleCalendarProvider(self._http, self.google)

    def resolve(self, connection: Connection) -> CalendarProvider | None:
        """The provider for a connection, or None (never sample data for a real account)."""
        match connection.provider:
            case "outlook":
                return self._graph
            case "google":
                return self._google_provider
            case "icloud":
                live = self.icloud
                return live if live is not None and live.connection_id == connection.id else None
            case "demo":
                return self.demo

    # --- what the owner sees ----------------------------------------------------------------

    def state(self, provider: Literal["outlook", "google"]) -> ProviderState:
        listener = self._listeners.get(provider, ListenerStatus(False, "not_started"))
        if provider == "outlook":
            cache = None if self._msal_cache is None else self._msal_cache.status
            return ProviderState(
                self.microsoft_setup.configured, listener, cache, self.microsoft_setup.steps
            )
        vault = None if self._vault is None else self._vault.status
        steps = (
            ()
            if self.google_configured
            else (
                "In Google Cloud enable the Calendar API and create a Desktop app OAuth client "
                "(see docs/calendar-setup.md).",
                "Put its id and secret in .env as GOOGLE_CALENDAR_CLIENT_ID and "
                "GOOGLE_CALENDAR_CLIENT_SECRET, then restart SIVART.",
            )
        )
        return ProviderState(self.google_configured, listener, vault, steps)

    # --- lifecycle --------------------------------------------------------------------------

    async def _listen(self, name: str, app_for: Callable[[], object], port: int | None) -> Closer:
        if port is None:
            return _nothing
        try:
            listener = CallbackListener(app_for(), port)  # type: ignore[arg-type]
            self._listeners[name] = await listener.start()
        except Exception as exc:  # startup must not fail because sign-in could not start
            log.warning("calendar.listener_start_failed", error_type=type(exc).__name__)
            self._listeners[name] = ListenerStatus(False, "listener_failed")
            return _nothing
        return listener.stop

    def _limiter(self) -> SlidingWindowLimiter:
        return SlidingWindowLimiter(
            limit=CALLBACK_FAILURE_LIMIT, window_seconds=CALLBACK_WINDOW_SECONDS
        )

    async def start(self) -> Closer:
        """Build token stores off the event loop and start each configured provider's callback
        listener. Never raises; the returned function stops everything."""
        closers: list[Closer] = []
        hosts = self.settings.allowed_host_list
        if self.microsoft is not None:
            await asyncio.to_thread(self.msal_cache)
            sign_in = self.microsoft
            closers.append(
                await self._listen(
                    "outlook",
                    lambda: build_callback_app(
                        sign_in, hosts, self._limiter(), path=OUTLOOK_CALLBACK_PATH
                    ),
                    self.settings.outlook_callback_port,
                )
            )
        if self.google_configured:
            await asyncio.to_thread(self.google_vault)
            self._build_google()
            google = self.google
            if google is not None:
                closers.append(
                    await self._listen(
                        "google",
                        lambda: build_callback_app(
                            google, hosts, self._limiter(), path=GOOGLE_CALLBACK_PATH
                        ),
                        self.factories.google_port,
                    )
                )
        if self.icloud is not None:
            await self._attach_icloud(self.icloud)

        async def close() -> None:
            for closer in closers:
                await closer()
            if self._http is not None:
                await self._http.aclose()

        return close

    async def _attach_icloud(self, icloud: ICloudCalendarProvider) -> None:
        """The configured iCloud store becomes one connection; removing it is the owner's choice
        and sticks until the setting is cleared."""
        try:
            if await self.store.get_connection(icloud.connection_id) is None:
                now = self.clock()
                await self.store.add_connection(
                    Connection(
                        id=icloud.connection_id,
                        provider="icloud",
                        label="iCloud",
                        kind="personal",
                        status=ConnectionStatus.CONNECTED,
                        created_at=now,
                        updated_at=now,
                    ),
                    subject=str(icloud.connection_id),
                )
        except Exception as exc:
            log.warning("calendar.icloud_attach_failed", error_type=type(exc).__name__)
