"""The sign-in callback: the one page Microsoft or Google sends the browser back to (ADR 0007).

A tiny ASGI app on its own loopback listener (`CallbackListener`, 127.0.0.1 only), one per
provider. It serves one path, answers fixed pages, reflects nothing it was sent, writes no access
log and is not instrumented, so the code and state in its query never reach a log or a trace. It is
not an owner route: the owner routes that start a sign-in live in `calendar_routes.py`.

Nothing here logs or returns a token, code, state, PKCE verifier or provider error text.
"""

import asyncio
import contextlib
import math
import socket
import sys
from collections.abc import Awaitable, Callable, Collection, Generator, Mapping, MutableMapping
from dataclasses import dataclass
from typing import Any, Literal, Protocol, cast
from urllib.parse import parse_qsl

import structlog
import uvicorn
from uvicorn.protocols.http.h11_impl import H11Protocol

from apps.api.auth import host_of
from apps.api.ratelimit import SlidingWindowLimiter
from packages.calendar.auth.signins import SignInOutcome

log = structlog.get_logger(__name__)

CALLBACK_FAILURE_LIMIT = 10  # failed callbacks per client per window before a 429
CALLBACK_WINDOW_SECONDS = 300.0
MAX_QUERY_FIELDS = 16  # a real redirect carries a handful; more is not a provider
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
    return params if len(params) == len(pairs) else None  # a repeated key is never a provider


def build_callback_app(
    sign_in: SignInCompleter,
    allowed_hosts: Collection[str],
    limiter: SlidingWindowLimiter,
    *,
    path: str,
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
            log.warning("calendar.callback_failed")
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
