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
from pydantic import SecretStr

from apps.api.calendar_callback import CallbackListener, ListenerStatus, build_callback_app
from apps.api.ratelimit import SlidingWindowLimiter
from packages.calendar.auth.clients import (
    ClientProvider,
    SavedClients,
    checked_google_id,
    checked_google_secret,
    checked_outlook_id,
    checked_tenant,
)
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
from packages.core.settings import OUTLOOK_CALLBACK_PATH, OUTLOOK_DEFAULT_AUTHORITY, Settings

log = structlog.get_logger(__name__)

CALLBACK_FAILURE_LIMIT = 10  # failed callbacks per client per window before a 429
CALLBACK_WINDOW_SECONDS = 300.0
GOOGLE_CALLBACK_PORT = 8766
GOOGLE_TOKENS_FILE = "google-calendar.tokens"
CLIENTS_FILE = "calendar-clients.tokens"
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
    source: Literal["env", "saved"] | None = None  # where the sign-in app's id comes from
    credentials: TokenCacheStatus | None = None  # how saved ids are kept (only when `saved`)
    redirect_uri: str | None = None  # the address to register with the provider

    @property
    def available(self) -> bool:
        return self.configured and self.listener.running


async def _nothing() -> None:
    return None


_CREDENTIAL_STATUS = {
    "invalid_credentials": 422,
    "configured_in_env": 409,
    "already_configured": 409,
    "accounts_connected": 409,
    "sign_in_settings_invalid": 409,
    "save_failed": 503,
    "store_unavailable": 503,
}


class CredentialError(Exception):
    """Why sign-in app credentials were refused: a fixed code, never a value or provider text."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code
        self.status = _CREDENTIAL_STATUS[code]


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
    _clients_vault: RefreshTokenVault | None = field(init=False, default=None)
    _saved_outlook: str | None = field(init=False, default=None)
    _saved_tenant: str | None = field(init=False, default=None)
    _saved_google: tuple[str, SecretStr] | None = field(init=False, default=None)
    _closers: dict[str, Closer] = field(init=False, default_factory=lambda: dict[str, Closer]())
    _config_lock: asyncio.Lock = field(init=False, default_factory=asyncio.Lock)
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

    def clients_vault(self) -> RefreshTokenVault:
        """Where ids saved from Integrations live: encrypted if the platform allows, else memory."""
        with self._lock:
            if self._clients_vault is None:
                directory = self._token_dir()
                persistence = (
                    None
                    if directory is None
                    else open_persistence(directory, CLIENTS_FILE, self.factories.persistence)
                )
                self._clients_vault = RefreshTokenVault(persistence)
            return self._clients_vault

    # --- providers ---------------------------------------------------------------------------

    @property
    def _env_outlook(self) -> bool:
        return self.settings.outlook_client_id_checked is not None

    @property
    def _env_google(self) -> bool:
        secret = self.settings.google_calendar_client_secret
        return bool(self.settings.google_calendar_client_id.strip() and secret is not None)

    def _outlook_client_id(self) -> str | None:
        """`.env` wins; an id saved from Integrations is used only when `.env` has none."""
        return self.settings.outlook_client_id_checked or self._saved_outlook

    def _outlook_authority(self) -> str | None:
        """`.env` wins: a tenant saved from Integrations applies only while OUTLOOK_AUTHORITY is
        left at its default."""
        authority = self.settings.outlook_authority_checked
        if authority is None or self._saved_tenant is None:
            return authority
        if authority != OUTLOOK_DEFAULT_AUTHORITY:
            return authority
        return f"{OUTLOOK_DEFAULT_AUTHORITY.rsplit('/', 1)[0]}/{self._saved_tenant}"

    def _google_credentials(self) -> tuple[str, SecretStr] | None:
        secret = self.settings.google_calendar_client_secret
        client_id = self.settings.google_calendar_client_id.strip()
        if client_id and secret is not None:
            return client_id, secret
        return self._saved_google

    @property
    def google_configured(self) -> bool:
        return self._google_credentials() is not None

    def _adopt_saved(self) -> None:
        """Load what the owner saved earlier (blocking: it opens the token folder). It looks for
        the store's file first and touches nothing when there is none, so an API with nothing
        saved makes no folder and opens no store."""
        directory = self._token_dir()
        saved = (
            SavedClients(self.clients_vault())
            if directory is not None and (directory / CLIENTS_FILE).is_file()
            else None
        )
        self._saved_outlook = None if self._env_outlook or saved is None else saved.outlook()
        self._saved_tenant = (
            None if self._saved_outlook is None or saved is None else saved.tenant()
        )
        self._saved_google = None if self._env_google or saved is None else saved.google()
        self.microsoft_setup = microsoft_setup(self.settings, self._saved_outlook)

    def _ensure_http(self) -> None:
        if self._http is None:
            self._http = self.factories.http()

    def _build_microsoft(self) -> None:
        client_id = self._outlook_client_id()
        authority = self._outlook_authority()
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
        credentials = self._google_credentials()
        if self._http is None or credentials is None:
            return
        client_id, secret = credentials
        port = self.factories.google_port
        self.google = GoogleSignIn(
            client_id=client_id,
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
            source: Literal["env", "saved"] | None = (
                "env" if self._env_outlook else "saved" if self._saved_outlook else None
            )
            return ProviderState(
                self.microsoft_setup.configured,
                listener,
                cache,
                self.microsoft_setup.steps,
                source,
                self._credentials_status(source),
                self.settings.outlook_redirect_uri_checked,
            )
        vault = None if self._vault is None else self._vault.status
        steps = (
            ()
            if self.google_configured
            else (
                "In Google Cloud enable the Calendar API and create a Desktop app OAuth client "
                "(see docs/calendar-setup.md).",
                "Paste its id and secret into Integrations, or put them in .env as "
                "GOOGLE_CALENDAR_CLIENT_ID and GOOGLE_CALENDAR_CLIENT_SECRET and restart SIVART.",
            )
        )
        source = "env" if self._env_google else "saved" if self._saved_google else None
        return ProviderState(
            self.google_configured,
            listener,
            vault,
            steps,
            source,
            self._credentials_status(source),
            f"http://127.0.0.1:{self.factories.google_port}{GOOGLE_CALLBACK_PATH}",
        )

    def _credentials_status(
        self, source: Literal["env", "saved"] | None
    ) -> TokenCacheStatus | None:
        if source != "saved" or self._clients_vault is None:
            return None
        return self._clients_vault.status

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
        await asyncio.to_thread(self._adopt_saved)
        if self.microsoft_setup.configured or self.google_configured:
            self._ensure_http()
        if self.microsoft is None:
            self._build_microsoft()  # an id saved earlier may be what turns Outlook on
        await self._start_outlook()
        await self._start_google()
        if self.icloud is not None:
            await self._attach_icloud(self.icloud)

        async def close() -> None:
            for closer in list(self._closers.values()):
                await closer()
            self._closers.clear()
            if self._http is not None:
                await self._http.aclose()

        return close

    async def _start_outlook(self) -> None:
        sign_in = self.microsoft
        if sign_in is None:
            return
        await asyncio.to_thread(self.msal_cache)
        hosts = self.settings.allowed_host_list
        self._closers["outlook"] = await self._listen(
            "outlook",
            lambda: build_callback_app(sign_in, hosts, self._limiter(), path=OUTLOOK_CALLBACK_PATH),
            self.settings.outlook_callback_port,
        )

    async def _start_google(self) -> None:
        if not self.google_configured:
            return
        await asyncio.to_thread(self.google_vault)
        self._build_google()
        google = self.google
        if google is None:
            return
        hosts = self.settings.allowed_host_list
        self._closers["google"] = await self._listen(
            "google",
            lambda: build_callback_app(google, hosts, self._limiter(), path=GOOGLE_CALLBACK_PATH),
            self.factories.google_port,
        )

    # --- sign-in app credentials saved from Integrations (ADR 0008) --------------------------

    def _write_saved(
        self, provider: ClientProvider, client_id: str, secret: str | None, tenant: str | None
    ) -> None:
        saved = SavedClients(self.clients_vault())
        if provider == "outlook":
            saved.save_outlook(client_id, tenant)
        elif secret is not None:
            saved.save_google(client_id, secret)

    def _is_configured(self, provider: ClientProvider) -> bool:
        return (
            self._outlook_client_id() is not None
            if provider == "outlook"
            else self.google_configured
        )

    def _from_env(self, provider: ClientProvider) -> bool:
        return self._env_outlook if provider == "outlook" else self._env_google

    async def save_credentials(self, provider: ClientProvider, values: dict[str, object]) -> None:
        """Keep a sign-in app's credentials and turn the provider on now, with no restart.

        `.env` always wins: a provider configured there is never changed from the page. Replacing
        saved ids means removing them first. Raises `CredentialError` with a fixed code; no value
        is ever in an error, a log line or a response."""
        async with self._config_lock:
            if self._from_env(provider):
                raise CredentialError("configured_in_env")
            if self._is_configured(provider):
                raise CredentialError("already_configured")
            client_id, secret, tenant = self._checked(provider, values)
            if provider == "outlook" and (
                self.settings.outlook_authority_checked is None
                or self.settings.outlook_redirect_uri_checked is None
            ):
                raise CredentialError("sign_in_settings_invalid")
            try:
                await asyncio.to_thread(
                    self._write_saved,
                    provider,
                    client_id,
                    None if secret is None else secret.get_secret_value(),
                    tenant,
                )
            except Exception as exc:
                log.warning("calendar.credentials_save_failed", error_type=type(exc).__name__)
                raise CredentialError("save_failed") from None
            self._ensure_http()
            if provider == "outlook":
                self._saved_outlook, self._saved_tenant = client_id, tenant
                self.microsoft_setup = microsoft_setup(self.settings, client_id)
                self._build_microsoft()
                await self._start_outlook()
            else:
                self._saved_google = None if secret is None else (client_id, secret)
                await self._start_google()

    @staticmethod
    def _checked(
        provider: ClientProvider, values: dict[str, object]
    ) -> tuple[str, SecretStr | None, str | None]:
        if provider == "outlook":
            outlook_id = checked_outlook_id(values.get("client_id"))
            tenant = checked_tenant(values.get("tenant")) if "tenant" in values else None
            if (
                outlook_id is None
                or not set(values) <= {"client_id", "tenant"}
                or ("tenant" in values and tenant is None)
            ):
                raise CredentialError("invalid_credentials")
            return outlook_id, None, tenant
        google_id = checked_google_id(values.get("client_id"))
        secret = checked_google_secret(values.get("client_secret"))
        if google_id is None or secret is None or set(values) != {"client_id", "client_secret"}:
            raise CredentialError("invalid_credentials")
        return google_id, secret, None

    async def remove_credentials(self, provider: ClientProvider) -> None:
        """Forget saved ids and stop that provider's listener. Refused while an account uses them
        (its tokens could not be revoked), and for ids that come from `.env`. Repeating is safe."""
        async with self._config_lock:
            if self._from_env(provider):
                raise CredentialError("configured_in_env")
            saved = self._saved_outlook if provider == "outlook" else self._saved_google
            if saved is None:
                return
            try:
                in_use = any(
                    c.provider == provider and c.status is not ConnectionStatus.DISCONNECTED
                    for c in await self.store.list_connections()
                )
            except Exception:
                raise CredentialError("store_unavailable") from None
            if in_use:
                raise CredentialError("accounts_connected")
            closer = self._closers.pop(provider, None)
            if closer is not None:
                await closer()
            self._listeners.pop(provider, None)
            try:
                await asyncio.to_thread(SavedClients(self.clients_vault()).clear, provider)
            except Exception as exc:
                log.warning("calendar.credentials_clear_failed", error_type=type(exc).__name__)
                raise CredentialError("save_failed") from None
            if provider == "outlook":
                self.microsoft, self._graph = None, None
                self._saved_outlook = self._saved_tenant = None
                self.microsoft_setup = microsoft_setup(self.settings, None)
            else:
                self.google, self._google_provider, self._saved_google = None, None, None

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
