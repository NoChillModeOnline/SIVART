"""Outlook sign-in for the API (ADR 0006, Phase 2 slice 6b).

Two parts, kept apart on purpose:

* the owner routes (`build_outlook_router`): start a sign-in, show setup state and accounts. They
  are guarded like every owner route, so the owner API gains no public route;
* the callback, the one page Microsoft sends the browser back to: a tiny ASGI app on its own
  loopback listener (`CallbackListener`, 127.0.0.1 only). It serves one path, answers two fixed
  strings, reflects nothing it was sent, writes no access log and is not instrumented, so the code
  and state in its query never reach a log or a trace.

Nothing here logs or returns a token, code, state, PKCE verifier or Microsoft's error text.
"""

import asyncio
import contextlib
import math
import os
import socket
import sys
import threading
from collections.abc import Awaitable, Callable, Collection, Generator, Mapping, MutableMapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Protocol, cast
from urllib.parse import parse_qsl
from uuid import UUID

import httpx
import structlog
import uvicorn
from fastapi import APIRouter, Depends, HTTPException
from msal_extensions.persistence import BasePersistence  # pyright: ignore[reportMissingTypeStubs]
from pydantic import BaseModel
from uvicorn.protocols.http.h11_impl import H11Protocol

from apps.api.auth import Budget, OwnerAccess, host_of
from apps.api.ratelimit import SlidingWindowLimiter
from packages.core.settings import OUTLOOK_CALLBACK_PATH, Settings
from packages.integrations.outlook.auth import (
    LazyMsalClient,
    MsalClient,
    MsalTokenSource,
    OutlookSetup,
    OutlookSignIn,
    PendingSignIns,
    SignInAttempts,
    SignInOutcome,
    SignInRequest,
    TokenCache,
    TokenCacheLocationError,
    build_msal_client,
    forbidden_roots,
    outlook_setup,
    platform_persistence,
    resolve_cache_dir,
    scopes_for,
)
from packages.integrations.outlook.graph import GraphCalendarProvider, build_graph_client
from packages.integrations.outlook.models import AccountStatus
from packages.integrations.outlook.store import CalendarStore

log = structlog.get_logger(__name__)

CALLBACK_FAILURE_LIMIT = 10  # failed callbacks per client per window before a 429
CALLBACK_WINDOW_SECONDS = 300.0
MAX_QUERY_FIELDS = 16  # a real redirect carries a handful; more is not Microsoft
LISTENER_START_SECONDS = 5.0
LISTENER_STOP_SECONDS = 5.0
LOOPBACK = "127.0.0.1"

OK_PAGE = (
    b'<!doctype html><meta charset="utf-8"><title>SIVART</title>'
    b"<p>Sign-in finished. Return to SIVART.</p>"
)
FAILED_PAGE = (
    b'<!doctype html><meta charset="utf-8"><title>SIVART</title>'
    b"<p>Sign-in did not complete. Start again from SIVART.</p>"
)
NOT_FOUND_PAGE = b'<!doctype html><meta charset="utf-8"><title>SIVART</title><p>Not found.</p>'

Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]
Closer = Callable[[], Awaitable[None]]


# --- the callback page


class SignInCompleter(Protocol):
    async def complete(self, params: Mapping[str, str]) -> SignInOutcome: ...


async def _reply(
    send: Send, status: int, body: bytes, extra: tuple[tuple[bytes, bytes], ...] = ()
) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"text/html; charset=utf-8"),
                (b"content-length", str(len(body)).encode()),
                (b"cache-control", b"no-store"),
                (b"referrer-policy", b"no-referrer"),
                (b"content-security-policy", b"default-src 'none'"),
                (b"x-content-type-options", b"nosniff"),
                *extra,
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


def _client_key(scope: Scope) -> str:
    client = scope.get("client")
    if isinstance(client, (tuple, list)) and client:
        return str(cast("tuple[Any, ...]", client)[0])
    return "unknown"


def _query(scope: Scope) -> dict[str, str] | None:
    """The query as one value per key, or None if it is not a plausible redirect."""
    raw = scope.get("query_string", b"")
    try:
        pairs = parse_qsl(
            raw.decode("latin-1"), keep_blank_values=True, max_num_fields=MAX_QUERY_FIELDS
        )
    except ValueError:
        return None
    params = dict(pairs)
    return params if len(params) == len(pairs) else None  # a repeated key is never Microsoft


def build_callback_app(
    sign_in: SignInCompleter,
    allowed_hosts: Collection[str],
    limiter: SlidingWindowLimiter,
    *,
    path: str = OUTLOOK_CALLBACK_PATH,
) -> ASGIApp:
    """The callback as a plain ASGI app: GET on one path, nothing reflected, failures limited.

    Checks, in order: path, method, Host, the client's failure budget, the query's shape, then
    `sign_in.complete` (which checks the state, claims it once and classifies an `error` redirect
    without asking Microsoft). Every non-success is the same 400 and spends budget.
    """
    hosts = frozenset(host.lower() for host in allowed_hosts)

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return
        if scope.get("path") != path:
            await _reply(send, 404, NOT_FOUND_PAGE)
            return
        if scope.get("method") != "GET":
            await _reply(send, 405, FAILED_PAGE, ((b"allow", b"GET"),))
            return
        client = _client_key(scope)
        host_values = [v for k, v in scope.get("headers", []) if k.lower() == b"host"]
        host = host_of(host_values[0].decode("latin-1")) if len(host_values) == 1 else None
        if host is None or host not in hosts:
            limiter.record(client)
            await _reply(send, 400, FAILED_PAGE)
            return
        wait = limiter.retry_after(client)
        if wait is not None:
            retry = str(max(1, math.ceil(wait))).encode()
            await _reply(send, 429, FAILED_PAGE, ((b"retry-after", retry),))
            return
        params = _query(scope)
        if params is None:
            limiter.record(client)
            await _reply(send, 400, FAILED_PAGE)
            return
        try:
            outcome = await sign_in.complete(params)
        except Exception:  # whatever went wrong, the page is the same and says nothing
            log.warning("outlook.callback_failed")
            outcome = SignInOutcome("failed")
        if outcome.status == "connected":
            await _reply(send, 200, OK_PAGE)
            return
        limiter.record(client)
        await _reply(send, 400, FAILED_PAGE)

    return app


# --- the callback listener

ListenerReason = Literal["listening", "port_unavailable", "listener_failed", "not_started"]


@dataclass(frozen=True)
class ListenerStatus:
    running: bool
    reason: ListenerReason


class SilentProtocol(H11Protocol):
    """uvicorn's HTTP/1.1 protocol with access logging off, whatever the loggers look like.

    uvicorn decides whether to write an access line by asking whether the shared `uvicorn.access`
    logger has any handler, and `access_log=False` only clears that logger once, process-wide. Any
    handler attached afterwards (a log capture, an app's logging setup) would switch it back on, and
    the line carries the whole request, including the sign-in code and state. So this listener
    turns it off itself, and leaves the shared logger (and the API's own access log) alone.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.access_log = False


class QuietServer(uvicorn.Server):
    """A uvicorn server that does not take over the process's signal handlers.

    The stock `serve()` replaces SIGINT and SIGTERM, which would make Ctrl+C go to this little
    listener instead of the API that owns it.
    """

    @contextlib.contextmanager
    def capture_signals(self) -> Generator[None]:
        yield


class CallbackListener:
    """Serve `app` on 127.0.0.1:`port`, inside the API's event loop, until `stop()`.

    The socket is bound here, not by uvicorn, so a port that is taken is a reason code instead of a
    process exit. The address is the loopback interface only; nothing else can reach it.
    """

    def __init__(self, app: ASGIApp, port: int) -> None:
        self._app = app
        self._port = port
        self._server: QuietServer | None = None
        self._task: asyncio.Task[None] | None = None
        self._failed = False

    @property
    def server(self) -> uvicorn.Server | None:
        """The running uvicorn server, for tests and diagnostics; None when not running."""
        return self._server

    def _bind(self) -> socket.socket:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if sys.platform == "win32":
                # Windows: SO_REUSEADDR would let another process take the port over.
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((LOOPBACK, self._port))
            sock.setblocking(False)
        except OSError:
            sock.close()
            raise
        return sock

    async def start(self) -> ListenerStatus:
        try:
            sock = self._bind()
        except OSError:
            return ListenerStatus(False, "port_unavailable")
        config = uvicorn.Config(
            cast("Any", self._app),
            log_config=None,  # the stock config would re-configure logging and drop our redaction
            # No access line is ever written (the query holds the code and state); `SilentProtocol`
            # does that. `access_log` stays True only so uvicorn does not clear the shared
            # `uvicorn.access` logger, which would silence the API's own access log too.
            access_log=True,
            lifespan="off",
            proxy_headers=False,  # the client address is the socket's, not a header's
            server_header=False,
            date_header=False,
            http=SilentProtocol,
            ws="none",
            limit_concurrency=8,
            timeout_keep_alive=2,
        )
        server = QuietServer(config)
        self._server = server
        self._task = asyncio.create_task(self._serve(server, sock))
        deadline = asyncio.get_running_loop().time() + LISTENER_START_SECONDS
        while not server.started and not self._task.done():
            if asyncio.get_running_loop().time() > deadline:
                break
            await asyncio.sleep(0.01)
        if server.started and not self._failed:
            return ListenerStatus(True, "listening")
        await self.stop()
        return ListenerStatus(False, "listener_failed")

    async def _serve(self, server: QuietServer, sock: socket.socket) -> None:
        try:
            await server.serve(sockets=[sock])
        except SystemExit:  # uvicorn exits the process on a startup failure; never let it
            self._failed = True
        except Exception:
            self._failed = True
        finally:
            sock.close()

    async def stop(self) -> None:
        """Stop serving and free the port. Safe to call twice."""
        server, task = self._server, self._task
        self._server = self._task = None
        if server is None or task is None:
            return
        server.should_exit = True
        try:
            await asyncio.wait_for(task, timeout=LISTENER_STOP_SECONDS)
        except (TimeoutError, asyncio.CancelledError):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task


# --- one Outlook runtime for the whole API


def _real_msal(client_id: str, authority: str, cache: TokenCache) -> MsalClient:
    return build_msal_client(client_id=client_id, authority=authority, cache=cache)


@dataclass(frozen=True)
class OutlookFactories:
    """What touches the outside world, so tests can replace it. Production uses the defaults."""

    persistence: Callable[[str], BasePersistence] = platform_persistence
    msal: Callable[[str, str, TokenCache], MsalClient] = _real_msal
    graph_http: Callable[[], httpx.AsyncClient] = build_graph_client


async def _nothing() -> None:
    return None


@dataclass
class OutlookRuntime:
    """The one set of sign-in objects: shared pending sign-ins, one MSAL client and token cache.

    Built even when Outlook is not configured (it then holds no client and no listener), so the
    routes can say what is missing. Nothing here touches the network or the disk until it is used.
    """

    settings: Settings
    store: CalendarStore
    clock: Callable[[], datetime]
    factories: OutlookFactories = field(default_factory=OutlookFactories)
    setup: OutlookSetup = field(init=False)
    pending: PendingSignIns = field(init=False)
    attempts: SignInAttempts = field(init=False)
    sign_in: OutlookSignIn | None = field(init=False, default=None)
    provider: GraphCalendarProvider | None = field(init=False, default=None)
    listener_status: ListenerStatus = field(init=False)
    _cache: TokenCache | None = field(init=False, default=None)
    _cache_lock: threading.Lock = field(init=False, default_factory=threading.Lock)
    _listener: CallbackListener | None = field(init=False, default=None)
    _http: httpx.AsyncClient | None = field(init=False, default=None)

    def __post_init__(self) -> None:
        self.setup = outlook_setup(self.settings)
        self.pending = PendingSignIns(self.clock)
        self.attempts = SignInAttempts(self.clock)
        self.listener_status = ListenerStatus(False, "not_started")
        client_id = self.settings.outlook_client_id_checked
        authority = self.settings.outlook_authority_checked
        redirect = self.settings.outlook_redirect_uri_checked
        if not self.setup.configured or client_id is None or authority is None or redirect is None:
            return
        client = LazyMsalClient(
            lambda: self.factories.msal(client_id, authority, self.build_cache())
        )
        self.sign_in = OutlookSignIn(
            client=client,
            store=self.store,
            pending=self.pending,
            attempts=self.attempts,
            redirect_uri=redirect,
            clock=self.clock,
            scopes=scopes_for(self.settings),
        )
        self._http = self.factories.graph_http()
        self.provider = GraphCalendarProvider(
            self._http,
            MsalTokenSource(client, self.store, scopes_for(self.settings)),
            clock=self.clock,
            shared_mailboxes=self.settings.outlook_shared_mailbox_list,
            get_account=self.store.get_account,
        )

    @property
    def cache_persisted(self) -> bool | None:
        """Whether tokens are kept encrypted on disk; None until the cache has been built."""
        return None if self._cache is None else self._cache.status.persisted

    def build_cache(self) -> TokenCache:
        """The one token cache, built once (it makes a folder, so this runs on a worker thread)."""
        with self._cache_lock:
            if self._cache is None:
                try:
                    directory = resolve_cache_dir(
                        self.settings.outlook_token_cache_dir,
                        platform=sys.platform,
                        env=os.environ,
                        home=Path.home(),
                        forbidden=forbidden_roots(self.settings),
                    )
                    self._cache = TokenCache.build(
                        directory, persistence_factory=self.factories.persistence
                    )
                except TokenCacheLocationError:
                    log.warning("outlook.cache_location_refused")
                    self._cache = TokenCache.in_memory()  # never inside the repo or a root
            return self._cache

    async def start(self) -> Closer:
        """Start the callback listener when Outlook is configured. Never raises; the returned
        function stops it."""
        port = self.settings.outlook_callback_port
        if self.sign_in is None or port is None:
            return _nothing
        try:
            await asyncio.to_thread(self.build_cache)
            limiter = SlidingWindowLimiter(
                limit=CALLBACK_FAILURE_LIMIT, window_seconds=CALLBACK_WINDOW_SECONDS
            )
            app = build_callback_app(self.sign_in, self.settings.allowed_host_list, limiter)
            listener = CallbackListener(app, port)
            self.listener_status = await listener.start()
            self._listener = listener
        except Exception as exc:  # startup must not fail because sign-in could not start
            log.warning("outlook.listener_start_failed", error_type=type(exc).__name__)
            self.listener_status = ListenerStatus(False, "listener_failed")
            return _nothing
        return listener.stop

    async def aclose(self) -> None:
        if self._http is not None:
            await self._http.aclose()


# --- the owner routes


class SignInStartResponse(BaseModel):
    authorization_url: str
    attempt_id: UUID
    expires_in_seconds: int


class ListenerInfo(BaseModel):
    running: bool
    reason: ListenerReason


class AccountInfo(BaseModel):
    id: UUID
    label: str
    tenant_kind: str
    status: AccountStatus


class AttemptInfo(BaseModel):
    attempt_id: UUID
    label: str
    kind: str
    status: str
    account_id: UUID | None
    started_at: datetime


class OutlookStatusResponse(BaseModel):
    state: Literal["disconnected", "configured"]
    configured: bool
    steps: list[str]
    listener: ListenerInfo
    cache_persisted: bool | None
    accounts: list[AccountInfo]
    attempts: list[AttemptInfo]


def build_outlook_router(*, access: OwnerAccess, runtime: OutlookRuntime) -> APIRouter:
    """Start a sign-in and show the Outlook setup state. Owner only, like every owner route."""
    guard = access.guard(Budget.RUN)
    router = APIRouter(
        prefix="/integrations/outlook", tags=["outlook"], dependencies=[Depends(guard)]
    )

    @router.get("", response_model=OutlookStatusResponse)
    async def status() -> OutlookStatusResponse:
        try:
            accounts = await runtime.store.list_accounts()
        except Exception:
            raise HTTPException(503, "store_unavailable") from None
        listener = runtime.listener_status
        return OutlookStatusResponse(
            state=runtime.setup.state,
            configured=runtime.setup.configured,
            steps=list(runtime.setup.steps),
            listener=ListenerInfo(running=listener.running, reason=listener.reason),
            cache_persisted=runtime.cache_persisted,
            accounts=[
                AccountInfo(id=a.id, label=a.label, tenant_kind=a.tenant_kind, status=a.status)
                for a in accounts
                if a.provider == "outlook"
            ],
            attempts=[
                AttemptInfo(
                    attempt_id=a.attempt_id,
                    label=a.label,
                    kind=a.kind,
                    status=a.status,
                    account_id=a.account_id,
                    started_at=a.started_at,
                )
                for a in runtime.attempts.recent()
            ],
        )

    @router.post("/sign-in", response_model=SignInStartResponse)
    async def start_sign_in(body: SignInRequest) -> SignInStartResponse:
        if runtime.sign_in is None:
            raise HTTPException(503, "outlook_not_configured")
        if not runtime.listener_status.running:
            raise HTTPException(503, "sign_in_unavailable")
        try:
            started = await runtime.sign_in.start(body.label, body.kind)
        except ValueError:
            raise HTTPException(422, "invalid_sign_in_request") from None
        except RuntimeError:
            raise HTTPException(503, "sign_in_start_failed") from None
        return SignInStartResponse(
            authorization_url=started.authorization_url,
            attempt_id=started.attempt_id,
            expires_in_seconds=started.expires_in_seconds,
        )

    return router
