"""Browser sessions: an httpOnly cookie minted from the owner token, with Host and CSRF checks."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import APIRouter, Depends, FastAPI
from pydantic import SecretStr

from apps.api.auth import Budget, Limits
from apps.api.login import build_session_router
from apps.api.session import SESSION_COOKIE, SessionSigner
from tests.fakes import owner_access

TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
OTHER = "another-token-0123456789abcdef012345678"  # pragma: allowlist secret
BEARER = {"Authorization": f"Bearer {TOKEN}"}
START = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
HOSTS = ("localhost", "127.0.0.1")


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now


def make_app(
    clock: Clock,
    *,
    token: str | None = TOKEN,
    failures: int | None = None,
    requests: int | None = None,
) -> FastAPI:
    limits = (
        Limits.of(failures=failures or 1000, owner=requests or 1000, run=1000, propose=1000)
        if failures or requests
        else None
    )
    access = owner_access(token, hosts=HOSTS, limits=limits, clock=clock)
    protected = APIRouter(dependencies=[Depends(access.guard(Budget.OWNER))])

    @protected.get("/read")
    async def read() -> dict[str, bool]:
        return {"ok": True}

    @protected.post("/write")
    async def write() -> dict[str, bool]:
        return {"ok": True}

    app = FastAPI()
    app.include_router(protected)
    if token is not None:  # without a token there is no signer, so no login router
        app.include_router(build_session_router(access, clock=clock))
    return app


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
async def client(clock: Clock) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=make_app(clock))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
        yield http


async def login(client: httpx.AsyncClient) -> httpx.Response:
    return await client.post("/session", headers=BEARER)


async def test_logging_in_sets_a_strict_httponly_cookie(client: httpx.AsyncClient) -> None:
    response = await login(client)
    assert response.status_code == 200
    cookie = response.headers["set-cookie"].lower()
    assert f"{SESSION_COOKIE}=" in cookie
    assert "httponly" in cookie
    assert "samesite=strict" in cookie
    assert "max-age=3600" in cookie
    assert TOKEN not in response.headers["set-cookie"]
    assert TOKEN not in response.text


async def test_a_wrong_token_cannot_log_in(client: httpx.AsyncClient) -> None:
    response = await client.post("/session", headers={"Authorization": "Bearer nope"})
    assert response.status_code == 401
    assert "set-cookie" not in response.headers


async def test_the_session_cookie_authenticates_reads(client: httpx.AsyncClient) -> None:
    await login(client)
    assert (await client.get("/read")).status_code == 200
    assert (await client.get("/session")).status_code == 200


async def test_without_a_cookie_or_token_is_unauthorized(client: httpx.AsyncClient) -> None:
    assert (await client.get("/read")).status_code == 401
    assert (await client.get("/session")).status_code == 401


async def test_cookie_writes_need_the_csrf_header(client: httpx.AsyncClient) -> None:
    await login(client)
    assert (await client.post("/write")).status_code == 403
    assert (await client.post("/write", headers={"X-SIVART-CSRF": "1"})).status_code == 200


async def test_bearer_clients_need_no_csrf_header(client: httpx.AsyncClient) -> None:
    assert (await client.post("/write", headers=BEARER)).status_code == 200


async def test_a_cookie_replayed_to_an_unlisted_host_is_refused(clock: Clock) -> None:
    transport = httpx.ASGITransport(app=make_app(clock))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as good:
        await login(good)
        cookie = good.cookies[SESSION_COOKIE]
    async with httpx.AsyncClient(
        transport=transport, base_url="http://rebound.example", cookies={SESSION_COOKIE: cookie}
    ) as rebound:
        assert (await rebound.get("/read")).status_code == 403


async def test_a_tampered_cookie_is_unauthorized(client: httpx.AsyncClient) -> None:
    await login(client)
    good = client.cookies[SESSION_COOKIE]
    generation, expires, _signature = good.split(".")
    client.cookies.set(SESSION_COOKIE, f"{generation}.{int(expires) + 99999}.deadbeef")
    assert (await client.get("/read")).status_code == 401


async def test_the_cookie_expires(client: httpx.AsyncClient, clock: Clock) -> None:
    await login(client)
    clock.now += timedelta(hours=1, seconds=1)
    assert (await client.get("/read")).status_code == 401


async def test_rotating_the_owner_token_ends_every_session(clock: Clock) -> None:
    old = httpx.ASGITransport(app=make_app(clock))
    async with httpx.AsyncClient(transport=old, base_url="http://localhost") as first:
        await login(first)
        cookie = first.cookies[SESSION_COOKIE]
    rotated = httpx.ASGITransport(app=make_app(clock, token=OTHER))
    async with httpx.AsyncClient(
        transport=rotated, base_url="http://localhost", cookies={SESSION_COOKIE: cookie}
    ) as second:
        assert (await second.get("/read")).status_code == 401


async def test_logging_out_clears_the_cookie(client: httpx.AsyncClient) -> None:
    await login(client)
    response = await client.delete("/session", headers={"X-SIVART-CSRF": "1"})
    assert response.status_code == 200
    assert f'{SESSION_COOKIE}=""' in response.headers["set-cookie"]


async def test_logging_out_ends_a_copied_cookie_too(clock: Clock) -> None:
    transport = httpx.ASGITransport(app=make_app(clock))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as browser:
        await login(browser)
        copied = browser.cookies[SESSION_COOKIE]
        assert (await browser.delete("/session", headers={"X-SIVART-CSRF": "1"})).status_code == 200
    async with httpx.AsyncClient(
        transport=transport, base_url="http://localhost", cookies={SESSION_COOKIE: copied}
    ) as thief:
        assert (await thief.get("/read")).status_code == 401


async def test_signing_in_again_after_logging_out_works(client: httpx.AsyncClient) -> None:
    await login(client)
    await client.delete("/session", headers={"X-SIVART-CSRF": "1"})
    assert (await login(client)).status_code == 200
    assert (await client.get("/read")).status_code == 200


async def test_logging_out_needs_a_valid_session_so_it_cannot_be_used_to_lock_the_owner_out(
    clock: Clock,
) -> None:
    transport = httpx.ASGITransport(app=make_app(clock))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as owner:
        await login(owner)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as stranger:
            attempt = await stranger.delete("/session", headers={"X-SIVART-CSRF": "1"})
        assert attempt.status_code == 401
        assert (await owner.get("/read")).status_code == 200  # the owner's session survived


async def test_a_bearer_client_can_end_all_sessions(clock: Clock) -> None:
    transport = httpx.ASGITransport(app=make_app(clock))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as browser:
        await login(browser)
        cookie = browser.cookies[SESSION_COOKIE]
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as script:
        assert (await script.delete("/session", headers=BEARER)).status_code == 200
    async with httpx.AsyncClient(
        transport=transport, base_url="http://localhost", cookies={SESSION_COOKIE: cookie}
    ) as replay:
        assert (await replay.get("/read")).status_code == 401


async def test_bad_logins_lock_the_client_out_even_for_the_right_token(clock: Clock) -> None:
    transport = httpx.ASGITransport(app=make_app(clock, failures=2))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
        for _ in range(2):
            assert (
                await http.post("/session", headers={"Authorization": "Bearer nope"})
            ).status_code == 401
        locked = await login(http)
    assert locked.status_code == 429
    assert "retry-after" in locked.headers


async def test_with_no_token_configured_everything_is_disabled(clock: Clock) -> None:
    transport = httpx.ASGITransport(app=make_app(clock, token=None))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
        assert (await http.get("/read")).status_code == 503
        assert (await http.get("/read", headers=BEARER)).status_code == 503


async def test_requests_with_no_credentials_never_lock_the_client_out(clock: Clock) -> None:
    # The login page probes GET /session before anyone has signed in; that is not a guess.
    transport = httpx.ASGITransport(app=make_app(clock, failures=2))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
        for _ in range(10):
            assert (await http.get("/session")).status_code == 401
        assert (await login(http)).status_code == 200


async def test_a_cookie_from_an_unlisted_origin_is_refused(client: httpx.AsyncClient) -> None:
    await login(client)
    evil = await client.get("/read", headers={"Origin": "http://evil.example"})
    assert evil.status_code == 403
    assert (
        await client.get("/read", headers={"Origin": "http://localhost:5173"})
    ).status_code == 200


@pytest.mark.parametrize(
    "cookie",
    [
        "².9999999999.abc",  # superscript two: str.isdigit() is true, int() raises
        "1.².abc",
        f"{'9' * 5000}.1.abc",  # int() refuses more than 4300 digits
        f"1.{'9' * 5000}.abc",
        "1.2",
        "..",
    ],
)
async def test_a_malformed_cookie_is_unauthorized_never_a_server_error(
    client: httpx.AsyncClient, cookie: str
) -> None:
    header = f"{SESSION_COOKIE}={cookie}".encode("latin-1", "replace")
    response = await client.get("/read", headers=[(b"cookie", header)])
    assert response.status_code == 401


def test_the_signer_rejects_numbers_int_cannot_parse() -> None:
    signer = SessionSigner(SecretStr(TOKEN), ttl=timedelta(hours=1), clock=Clock())
    assert signer.valid(signer.issue()[0]) is True
    assert signer.valid("².1.abc") is False
    assert signer.valid("١٢.9.abc") is False  # Arabic-Indic digits
    assert signer.valid(f"{'9' * 5000}.1.abc") is False


async def test_stale_cookies_never_lock_the_owner_out(clock: Clock) -> None:
    transport = httpx.ASGITransport(app=make_app(clock, failures=2))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
        await login(http)
        clock.now += timedelta(hours=2)  # the cookie has expired
        for _ in range(5):
            assert (await http.get("/read")).status_code == 401
        assert (await login(http)).status_code == 200  # a real login still works
        assert (await http.get("/read")).status_code == 200


async def test_cookie_requests_spend_the_request_budget(clock: Clock) -> None:
    transport = httpx.ASGITransport(app=make_app(clock, requests=3))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
        await login(http)  # draws from the run budget, not this one
        statuses = [(await http.get("/read")).status_code for _ in range(4)]
    assert statuses == [200, 200, 200, 429]


async def test_bad_credentials_never_spend_the_request_budget(clock: Clock) -> None:
    transport = httpx.ASGITransport(app=make_app(clock, requests=1))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
        bad = {"Authorization": "Bearer nope"}
        assert [(await http.get("/read", headers=bad)).status_code for _ in range(3)] == [401] * 3
        http.cookies.set(SESSION_COOKIE, "1.2.forged")
        assert (await http.get("/read")).status_code == 401
        http.cookies.clear()
        assert (await http.get("/read", headers=BEARER)).status_code == 200


async def test_repeated_bad_tokens_lock_out_even_a_valid_cookie(clock: Clock) -> None:
    transport = httpx.ASGITransport(app=make_app(clock, failures=2))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
        await login(http)
        cookie = http.cookies[SESSION_COOKIE]
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as other:
        for _ in range(2):
            refused = await other.get("/read", headers={"Authorization": "Bearer wrong"})
            assert refused.status_code == 401
        locked = await other.get("/read", cookies={SESSION_COOKIE: cookie})
    assert locked.status_code == 429


async def test_login_is_bearer_only_so_a_cookie_cannot_mint_another(
    client: httpx.AsyncClient,
) -> None:
    await login(client)
    assert (await client.post("/session", headers={"X-SIVART-CSRF": "1"})).status_code == 401
