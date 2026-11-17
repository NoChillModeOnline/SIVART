"""The sign-in callback over real HTTP, end to end and under attack.

A real listener on a free loopback port, real HTTP requests, the real sign-in service and store, and
a stand-in for Microsoft. This is what a browser, or anything else on this machine, can actually do
to the one page that is open to it.
"""

import socket
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import httpx
import pytest

from apps.api.integrations import OutlookFactories, OutlookRuntime
from packages.core.settings import OUTLOOK_CALLBACK_PATH, Settings
from packages.integrations.outlook.auth import MsalClient, TokenCache
from packages.integrations.outlook.memory import InMemoryCalendarStore
from tests.outlook_rig import CLIENT_ID, Clock, FakeMsal, granted

TENANT = "5d1c1f3e-0000-4000-8000-00000000a001"
OK_TEXT = b"Sign-in finished. Return to SIVART."
FAILED_TEXT = b"Sign-in did not complete. Start again from SIVART."


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@dataclass
class Stack:
    runtime: OutlookRuntime
    fake: FakeMsal
    clock: Clock
    port: int
    http: httpx.AsyncClient

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    async def begin(self, uid: str = "u1") -> str:
        self.fake.exchange = granted(uid, TENANT)
        assert self.runtime.sign_in is not None
        await self.runtime.sign_in.start("Work", "work")
        return str(self.fake.initiated[-1]["state"])

    async def hit(self, query: str, *, host: str | None = None, path: str | None = None) -> Any:
        headers = {"host": host} if host is not None else {}
        return await self.http.get(
            f"{self.base}{path or OUTLOOK_CALLBACK_PATH}?{query}", headers=headers
        )


@pytest.fixture
async def stack(tmp_path: Any) -> AsyncGenerator[Stack]:
    port, fake, clock = free_port(), FakeMsal(), Clock()

    def persistence(location: str) -> Any:
        raise RuntimeError("no encryption on this host")  # memory-only: nothing touches the disk

    def msal(client_id: str, authority: str, cache: TokenCache) -> MsalClient:
        return fake

    def new_http() -> httpx.AsyncClient:
        return httpx.AsyncClient()

    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        outlook_client_id=CLIENT_ID,
        outlook_redirect_uri=f"http://127.0.0.1:{port}{OUTLOOK_CALLBACK_PATH}",
        outlook_token_cache_dir=str(tmp_path / "cache"),
    )
    runtime = OutlookRuntime(
        settings=settings,
        store=InMemoryCalendarStore(),
        clock=clock,
        factories=OutlookFactories(persistence=persistence, msal=msal, graph_http=new_http),
    )
    stop = await runtime.start()
    assert runtime.listener_status.running, runtime.listener_status
    async with httpx.AsyncClient(trust_env=False, timeout=5) as http:
        yield Stack(runtime, fake, clock, port, http)
    await stop()
    await runtime.aclose()


# --- the honest path ------------------------------------------------------------------------------


async def test_a_sign_in_completes_over_real_http_and_cannot_be_replayed(stack: Stack) -> None:
    state = await stack.begin()

    first = await stack.hit(f"code=authcode-1&state={state}")
    replay = await stack.hit(f"code=authcode-1&state={state}")

    assert (first.status_code, OK_TEXT in first.content) == (200, True)
    assert (replay.status_code, FAILED_TEXT in replay.content) == (400, True)
    accounts = await stack.runtime.store.list_accounts()
    assert [(a.label, a.status) for a in accounts] == [("Work", "connected")]
    assert stack.fake.exchanged == 1  # the replay never reached Microsoft


# --- the same answer for every kind of failure ----------------------------------------------------


async def test_every_way_of_not_completing_is_the_same_400_page_over_the_wire(
    stack: Stack,
) -> None:
    valid = await stack.begin()
    answers = {
        "no state": await stack.hit("code=c"),
        "unknown": await stack.hit("code=c&state=never-issued"),
        "oversized": await stack.hit(f"code=c&state={'a' * 200}"),
        "odd characters": await stack.hit("code=c&state=%3Cscript%3E"),
        "duplicate": await stack.hit(f"state={valid}&state={valid}&code=c"),
        "wrong host": await stack.hit(f"code=c&state={valid}", host="evil.example"),
        "foreign host with port": await stack.hit(f"code=c&state={valid}", host="evil.test:80"),
    }

    for name, response in answers.items():
        assert response.status_code == 400, name
        assert response.content == answers["no state"].content, name
        assert response.headers["content-security-policy"] == "default-src 'none'", name
        assert response.headers["cache-control"] == "no-store", name
        assert response.headers["referrer-policy"] == "no-referrer", name
    # none of those burned the real state
    assert (await stack.hit(f"code=c&state={valid}")).status_code == 200


async def test_an_expired_sign_in_is_refused_over_real_http(stack: Stack) -> None:
    state = await stack.begin()
    stack.clock.now += timedelta(minutes=11)

    response = await stack.hit(f"code=c&state={state}")

    assert response.status_code == 400
    assert await stack.runtime.store.list_accounts() == []
    assert stack.fake.exchanged == 0


async def test_cancelling_at_microsoft_is_recorded_as_abandoned_without_asking_microsoft(
    stack: Stack,
) -> None:
    state = await stack.begin()

    response = await stack.hit(f"error=access_denied&state={state}")

    assert response.status_code == 400
    assert stack.runtime.attempts.recent()[0].status == "abandoned"
    assert stack.fake.exchanged == 0


# --- only this one page is open -------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/health/live",
        "/approvals",
        "/actions",
        "/integrations/outlook",
        "/integrations/outlook/sign-in",
        "/session",
        "/docs",
        "/openapi.json",
    ],
)
async def test_nothing_of_the_owner_api_is_reachable_on_the_callback_port(
    stack: Stack, path: str
) -> None:
    response = await stack.hit("", path=path)
    nowhere = await stack.hit("", path="/no/such/page")

    assert response.status_code == 404
    assert response.content == nowhere.content  # one fixed page, whatever was asked for
    assert b"Not found." in response.content


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH"])
async def test_only_get_works_on_the_callback_over_real_http(stack: Stack, method: str) -> None:
    response = await stack.http.request(method, f"{stack.base}{OUTLOOK_CALLBACK_PATH}")

    assert response.status_code == 405
    assert response.headers["allow"] == "GET"


# --- flooding and secrets -------------------------------------------------------------------------


async def test_a_flood_of_bad_redirects_is_throttled_and_never_burns_a_real_state(
    stack: Stack,
) -> None:
    state = await stack.begin()
    statuses = [(await stack.hit("code=c&state=guess")).status_code for _ in range(12)]
    blocked = await stack.hit(f"code=c&state={state}")

    assert statuses[:10] == [400] * 10
    assert set(statuses[10:]) == {429}
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) >= 1
    assert len(stack.runtime.pending) == 1  # the real sign-in is still waiting, untouched


async def test_codes_states_and_error_text_are_never_reflected_or_logged(
    stack: Stack, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    marker = "LEAK-CHECK-0123456789"
    state = await stack.begin()
    responses = [
        await stack.hit(f"code={marker}&state={state}"),
        await stack.hit(f"error={marker}&error_description=AADSTS65001%20{marker}&state={marker}"),
        await stack.hit(f"{marker}={marker}"),
    ]

    out, err = capsys.readouterr()
    server_side = [r for r in caplog.records if not r.name.startswith(("httpx", "httpcore"))]
    haystack = out + err + " ".join(r.getMessage() for r in server_side)
    for response in responses:
        assert marker.encode() not in response.content
        assert marker not in " ".join(response.headers.values())
    assert marker not in haystack
    assert state not in haystack


async def test_stopping_frees_the_port_for_the_next_start(tmp_path: Any) -> None:
    port = free_port()
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        outlook_client_id=CLIENT_ID,
        outlook_redirect_uri=f"http://127.0.0.1:{port}{OUTLOOK_CALLBACK_PATH}",
        outlook_token_cache_dir=str(tmp_path / "cache"),
    )

    def persistence(location: str) -> Any:
        raise RuntimeError("no encryption on this host")

    def fresh_msal(client_id: str, authority: str, cache: TokenCache) -> MsalClient:
        return FakeMsal()

    def new_http() -> httpx.AsyncClient:
        return httpx.AsyncClient()

    def build() -> OutlookRuntime:
        return OutlookRuntime(
            settings=settings,
            store=InMemoryCalendarStore(),
            clock=Clock(),
            factories=OutlookFactories(
                persistence=persistence,
                msal=fresh_msal,
                graph_http=new_http,
            ),
        )

    first = build()
    stop_first = await first.start()
    assert first.listener_status.running
    await stop_first()
    await first.aclose()

    second = build()
    stop_second = await second.start()
    assert second.listener_status.running  # the port came back
    await stop_second()
    await second.aclose()
