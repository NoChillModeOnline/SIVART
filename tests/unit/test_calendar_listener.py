"""The callback listener: a real socket, a real uvicorn server, and the promises made about both.

It binds 127.0.0.1 only, never exits the process, leaves the process's signals and logging alone,
writes no access log (the query holds the code and state) and frees its port when stopped.
"""

import logging
import signal
import socket
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from apps.api import calendar_callback as integrations
from apps.api.calendar_callback import CallbackListener, build_callback_app
from apps.api.ratelimit import SlidingWindowLimiter
from packages.core.settings import OUTLOOK_CALLBACK_PATH
from tests.calendar_rig import Rig

FAILED_TEXT = b"Sign-in did not complete. Start again from SIVART."


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture
def port() -> int:
    return free_port()


def make_app(rig: Rig) -> Any:
    limiter = SlidingWindowLimiter(limit=10, window_seconds=300)
    return build_callback_app(
        rig.signin, ("127.0.0.1", "localhost"), limiter, path=OUTLOOK_CALLBACK_PATH
    )


@pytest.fixture
async def listener(port: int) -> AsyncIterator[CallbackListener]:
    started = CallbackListener(make_app(Rig()), port)
    status = await started.start()
    assert status.running, status
    yield started
    await started.stop()


@pytest.fixture
def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(trust_env=False, timeout=5)  # never a proxy: this is loopback


# --- it serves the one page over real HTTP ---------------------------------------------------


async def test_it_answers_the_callback_over_real_http(
    listener: CallbackListener, port: int, client: httpx.AsyncClient
) -> None:
    async with client:
        response = await client.get(
            f"http://127.0.0.1:{port}{OUTLOOK_CALLBACK_PATH}",
            params={"state": "nope", "code": "c"},
        )
        other = await client.get(f"http://127.0.0.1:{port}/approvals")

    assert response.status_code == 400
    assert FAILED_TEXT in response.content
    assert response.headers["content-security-policy"] == "default-src 'none'"
    assert response.headers["cache-control"] == "no-store"
    assert other.status_code == 404  # nothing but the callback exists on this port
    assert "server" not in response.headers  # no server banner
    assert "date" not in response.headers


async def test_the_listener_is_bound_to_loopback_ipv4_only(
    listener: CallbackListener, port: int
) -> None:
    server = listener.server  # the only way to read what it really bound
    assert server is not None
    bound = [s.getsockname() for srv in server.servers for s in srv.sockets]

    assert bound == [("127.0.0.1", port)]


async def test_the_server_is_configured_not_to_log_trace_or_trust_headers(
    listener: CallbackListener,
) -> None:
    server = listener.server
    assert server is not None
    config = server.config

    assert config.http is integrations.SilentProtocol  # the only thing that stops access lines
    assert config.log_config is None  # the stock config would replace our redacting log setup
    assert config.proxy_headers is False  # the client address is the socket's
    assert config.lifespan == "off"
    assert config.ws == "none"
    assert config.server_header is False
    assert config.date_header is False


async def test_a_request_with_a_secret_query_writes_no_access_line_even_if_a_handler_exists(
    listener: CallbackListener,
    port: int,
    client: httpx.AsyncClient,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    # uvicorn writes access lines whenever the shared `uvicorn.access` logger has a handler. Give it
    # one, as a log capture or an app's logging setup would, and the listener must stay silent.
    caplog.set_level(logging.DEBUG)
    extra = logging.StreamHandler()
    logging.getLogger("uvicorn.access").addHandler(extra)
    marker = "SECRET-CODE-0123456789"
    try:
        async with client:
            await client.get(
                f"http://127.0.0.1:{port}{OUTLOOK_CALLBACK_PATH}",
                params={"state": marker, "code": marker},
            )
    finally:
        logging.getLogger("uvicorn.access").removeHandler(extra)

    out, err = capsys.readouterr()
    server_side = [r for r in caplog.records if not r.name.startswith(("httpx", "httpcore"))]
    assert [r for r in server_side if r.name == "uvicorn.access"] == []
    assert marker not in " ".join(r.getMessage() for r in server_side) + out + err


async def test_starting_the_listener_leaves_the_apis_own_access_log_alone(port: int) -> None:
    access = logging.getLogger("uvicorn.access")
    before = (list(access.handlers), access.propagate, access.disabled)
    listener = CallbackListener(make_app(Rig()), port)

    assert (await listener.start()).running
    during = (list(access.handlers), access.propagate, access.disabled)
    await listener.stop()

    assert during == before  # the owner API's access lines keep working


async def test_a_forwarded_for_header_does_not_change_who_the_caller_is(
    listener: CallbackListener, port: int, client: httpx.AsyncClient
) -> None:
    async with client:
        for n in range(10):  # ten failures from this one client, each claiming a different address
            await client.get(
                f"http://127.0.0.1:{port}{OUTLOOK_CALLBACK_PATH}",
                params={"state": "nope"},
                headers={"x-forwarded-for": f"10.0.0.{n}"},
            )
        blocked = await client.get(
            f"http://127.0.0.1:{port}{OUTLOOK_CALLBACK_PATH}",
            params={"state": "nope"},
            headers={"x-forwarded-for": "10.9.9.9"},
        )

    assert blocked.status_code == 429  # one client, however many addresses it claims


# --- it never takes over the process ----------------------------------------------------------


async def test_starting_and_stopping_leave_signals_and_logging_as_they_were(port: int) -> None:
    sigint, sigterm = signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM)
    root_handlers = list(logging.getLogger().handlers)
    uvicorn_handlers = list(logging.getLogger("uvicorn").handlers)
    uvicorn_level = logging.getLogger("uvicorn").level
    listener = CallbackListener(make_app(Rig()), port)

    assert (await listener.start()).running
    during = (signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM))
    await listener.stop()

    assert during == (sigint, sigterm)  # Ctrl+C still belongs to the API
    assert (signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM)) == (sigint, sigterm)
    assert logging.getLogger().handlers == root_handlers
    assert logging.getLogger("uvicorn").handlers == uvicorn_handlers
    assert logging.getLogger("uvicorn").level == uvicorn_level


async def test_a_port_that_is_taken_is_a_reason_code_not_an_exit(port: int) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as squatter:
        squatter.bind(("127.0.0.1", port))
        squatter.listen()
        listener = CallbackListener(make_app(Rig()), port)

        status = await listener.start()

        assert (status.running, status.reason) == (False, "port_unavailable")
        await listener.stop()  # safe even though it never started


async def test_a_uvicorn_startup_exit_never_escapes_the_task(
    port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def die(self: object, sockets: object = None) -> None:
        raise SystemExit(3)  # what uvicorn does when it cannot start

    monkeypatch.setattr(integrations.QuietServer, "serve", die)
    listener = CallbackListener(make_app(Rig()), port)

    status = await listener.start()

    assert (status.running, status.reason) == (False, "listener_failed")
    await listener.stop()


async def test_a_failure_inside_the_server_is_a_reason_code(
    port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def boom(self: object, sockets: object = None) -> None:
        raise RuntimeError("detail that must not escape")

    monkeypatch.setattr(integrations.QuietServer, "serve", boom)
    listener = CallbackListener(make_app(Rig()), port)

    status = await listener.start()

    assert (status.running, status.reason) == (False, "listener_failed")


async def test_stopping_twice_is_safe_and_frees_the_port(port: int) -> None:
    listener = CallbackListener(make_app(Rig()), port)
    assert (await listener.start()).running

    await listener.stop()
    await listener.stop()

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as again:
        again.bind(("127.0.0.1", port))  # free to bind again
    restarted = CallbackListener(make_app(Rig()), port)
    assert (await restarted.start()).running
    await restarted.stop()
