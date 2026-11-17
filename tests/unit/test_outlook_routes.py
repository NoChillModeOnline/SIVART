"""The Outlook owner routes: start a sign-in and show where setup stands.

Both are owner-only. Not configured, they say what is missing and touch nothing outside: no
Microsoft client, no token folder, no HTTP client. Responses carry codes and labels, never tokens
or events.
"""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI

from apps.api.integrations import (
    ListenerStatus,
    OutlookFactories,
    OutlookRuntime,
    build_outlook_router,
)
from packages.core.settings import Settings
from packages.integrations.outlook.auth import MsalClient, TokenCache
from packages.integrations.outlook.models import CalendarAccount
from tests.fakes import owner_access
from tests.outlook_rig import CLIENT_ID, REDIRECT, Clock, FakeMsal

TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def make_settings(**values: str) -> Settings:
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def configured_settings() -> Settings:
    return make_settings(outlook_client_id=CLIENT_ID, outlook_redirect_uri=REDIRECT)


@dataclass
class Touched:
    """What the factories were asked to build: nothing, unless Outlook is configured and used."""

    msal: int = 0
    http: int = 0
    persistence: int = 0
    fake: FakeMsal = field(default_factory=FakeMsal)


@dataclass
class Harness:
    client: httpx.AsyncClient
    runtime: OutlookRuntime
    touched: Touched


def factories(touched: Touched) -> OutlookFactories:
    def msal(client_id: str, authority: str, cache: TokenCache) -> MsalClient:
        touched.msal += 1
        return touched.fake

    def http() -> httpx.AsyncClient:
        touched.http += 1
        return httpx.AsyncClient()

    def persistence(location: str) -> Any:
        touched.persistence += 1
        raise RuntimeError("no encryption on this host")

    return OutlookFactories(persistence=persistence, msal=msal, graph_http=http)


@pytest.fixture
def clock() -> Clock:
    return Clock()


def build(
    settings: Settings, clock: Clock, *, listening: bool = True
) -> tuple[FastAPI, OutlookRuntime, Touched]:
    from packages.integrations.outlook.memory import InMemoryCalendarStore

    touched = Touched()
    runtime = OutlookRuntime(
        settings=settings, store=InMemoryCalendarStore(), clock=clock, factories=factories(touched)
    )
    if listening:
        runtime.listener_status = ListenerStatus(True, "listening")
    app = FastAPI()
    app.include_router(build_outlook_router(access=owner_access(), runtime=runtime))
    return app, runtime, touched


@pytest.fixture
def make_api(clock: Clock) -> Callable[..., Any]:
    async def start(settings: Settings, *, listening: bool = True) -> Harness:
        app, runtime, touched = build(settings, clock, listening=listening)
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", headers=AUTH
        )
        return Harness(client, runtime, touched)

    return start


@pytest.fixture
async def configured(make_api: Callable[..., Any]) -> AsyncIterator[Harness]:
    harness = await make_api(configured_settings())
    async with harness.client:
        yield harness


@pytest.fixture
async def unconfigured(make_api: Callable[..., Any]) -> AsyncIterator[Harness]:
    harness = await make_api(make_settings(), listening=False)
    async with harness.client:
        yield harness


# --- not configured: say what is missing, touch nothing -------------------------------------------


async def test_without_credentials_status_says_disconnected_with_setup_steps(
    unconfigured: Harness,
) -> None:
    response = await unconfigured.client.get("/integrations/outlook")

    body = response.json()
    assert response.status_code == 200
    assert body["state"] == "disconnected"
    assert body["configured"] is False
    assert any("OUTLOOK_CLIENT_ID" in step for step in body["steps"])
    assert body["listener"] == {"running": False, "reason": "not_started"}
    assert body["accounts"] == []
    assert body["attempts"] == []
    assert body["cache_persisted"] is None


async def test_not_configured_touches_no_microsoft_client_no_folder_and_no_http_client(
    unconfigured: Harness,
) -> None:
    await unconfigured.client.get("/integrations/outlook")
    await unconfigured.client.post("/integrations/outlook/sign-in", json={"label": "Work"})

    touched = unconfigured.touched
    assert (touched.msal, touched.http, touched.persistence) == (0, 0, 0)
    assert unconfigured.runtime.provider is None  # never fake data for a real account


async def test_starting_a_sign_in_when_not_configured_is_a_503_with_a_code(
    unconfigured: Harness,
) -> None:
    response = await unconfigured.client.post(
        "/integrations/outlook/sign-in", json={"label": "Work"}
    )

    assert response.status_code == 503
    assert response.json() == {"detail": "outlook_not_configured"}


# --- start a sign-in ------------------------------------------------------------------------------


async def test_starting_a_sign_in_returns_microsofts_address_and_how_long_it_lasts(
    configured: Harness,
) -> None:
    response = await configured.client.post(
        "/integrations/outlook/sign-in", json={"label": "Work", "kind": "school"}
    )

    body = response.json()
    assert response.status_code == 200
    assert set(body) == {"authorization_url", "attempt_id", "expires_in_seconds"}
    assert body["authorization_url"].startswith("https://login.microsoftonline.com/")
    assert UUID(body["attempt_id"])
    assert body["expires_in_seconds"] == 600
    assert len(configured.runtime.pending) == 1
    flow = configured.touched.fake.initiated[-1]
    assert flow["scope"] == ["Calendars.ReadBasic"]
    assert flow["redirect_uri"] == REDIRECT


async def test_status_shows_the_started_attempt_as_pending(configured: Harness) -> None:
    started = (
        await configured.client.post("/integrations/outlook/sign-in", json={"label": "Work"})
    ).json()

    body = (await configured.client.get("/integrations/outlook")).json()

    assert body["state"] == "configured"
    assert body["listener"] == {"running": True, "reason": "listening"}
    assert [(a["attempt_id"], a["label"], a["status"]) for a in body["attempts"]] == [
        (started["attempt_id"], "Work", "pending")
    ]


async def test_a_sign_in_cannot_start_while_the_callback_listener_is_down(
    make_api: Callable[..., Any],
) -> None:
    harness = await make_api(configured_settings(), listening=False)
    harness.runtime.listener_status = ListenerStatus(False, "port_unavailable")
    async with harness.client:
        response = await harness.client.post(
            "/integrations/outlook/sign-in", json={"label": "Work"}
        )
        status = await harness.client.get("/integrations/outlook")

    assert response.status_code == 503
    assert response.json() == {"detail": "sign_in_unavailable"}
    assert harness.touched.fake.initiated == []  # nobody was sent to a page that cannot answer
    assert status.json()["listener"] == {"running": False, "reason": "port_unavailable"}


async def test_a_failing_microsoft_client_is_a_503_that_carries_no_text(
    configured: Harness,
) -> None:
    configured.touched.fake.raise_on = {"initiate_auth_code_flow"}

    response = await configured.client.post("/integrations/outlook/sign-in", json={"label": "Work"})

    assert response.status_code == 503
    assert response.json() == {"detail": "sign_in_start_failed"}
    assert "sk-live" not in response.text
    assert "Bearer" not in response.text


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"label": ""},
        {"label": "   "},
        {"label": "x" * 500},
        {"label": "Work", "kind": "personal"},  # personal is detected, never declared
        {"label": "Work", "kind": "work", "extra": "field"},
        {"label": "bad\x00label"},
    ],
)
async def test_an_unusable_request_is_a_422_and_starts_nothing(
    configured: Harness, body: dict[str, Any]
) -> None:
    response = await configured.client.post("/integrations/outlook/sign-in", json=body)

    assert response.status_code == 422
    assert len(configured.runtime.pending) == 0
    assert configured.touched.fake.initiated == []


async def test_the_address_and_state_never_reach_the_logs(
    configured: Harness, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    await configured.client.post("/integrations/outlook/sign-in", json={"label": "Work"})

    state = configured.touched.fake.initiated[-1]["state"]
    out, err = capsys.readouterr()
    assert state not in out + err + caplog.text


# --- who may call it ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"),
    [("GET", "/integrations/outlook"), ("POST", "/integrations/outlook/sign-in")],
)
async def test_without_the_owners_credentials_both_routes_are_401(
    make_api: Callable[..., Any], method: str, path: str
) -> None:
    harness = await make_api(configured_settings())
    async with harness.client:
        response = await harness.client.request(
            method, path, json={"label": "Work"}, headers={"Authorization": "Bearer wrong"}
        )

    assert response.status_code == 401
    assert harness.touched.fake.initiated == []


# --- what the status shows ------------------------------------------------------------------------


async def test_status_lists_outlook_accounts_with_label_kind_and_state_and_nothing_else(
    configured: Harness,
) -> None:
    store = configured.runtime.store
    outlook = CalendarAccount.model_validate(
        {
            "id": UUID(int=1),
            "provider": "outlook",
            "label": "Work",
            "tenant_kind": "work",
            "status": "connected",
        }
    )
    demo = outlook.model_copy(update={"id": UUID(int=2), "provider": "fake", "label": "Demo"})
    await store.add_account(outlook, msal_account_id="uid.tid", at=configured.runtime.clock())
    await store.add_account(demo, msal_account_id=None, at=configured.runtime.clock())

    body = (await configured.client.get("/integrations/outlook")).json()

    assert body["accounts"] == [
        {
            "id": str(UUID(int=1)),
            "label": "Work",
            "tenant_kind": "work",
            "status": "connected",
        }
    ]  # the demo account is not an Outlook account, and no sign-in identifier is shown
    assert "uid.tid" not in str(body)


async def test_a_completed_sign_in_shows_as_a_connected_account_and_attempt(
    configured: Harness,
) -> None:
    from tests.outlook_rig import granted

    configured.touched.fake.exchange = granted("uid-1", "5d1c1f3e-0000-4000-8000-00000000a001")
    await configured.client.post("/integrations/outlook/sign-in", json={"label": "Work"})
    state = configured.touched.fake.initiated[-1]["state"]
    assert configured.runtime.sign_in is not None
    await configured.runtime.sign_in.complete({"code": "c", "state": state})

    body = (await configured.client.get("/integrations/outlook")).json()

    assert [(a["label"], a["status"]) for a in body["accounts"]] == [("Work", "connected")]
    assert body["attempts"][0]["status"] == "connected"


async def test_status_never_carries_tokens_events_or_sign_in_secrets(configured: Harness) -> None:
    await configured.client.post("/integrations/outlook/sign-in", json={"label": "Work"})

    body = (await configured.client.get("/integrations/outlook")).json()

    assert set(body) == {
        "state",
        "configured",
        "steps",
        "listener",
        "cache_persisted",
        "accounts",
        "attempts",
    }
    text = str(body)
    assert configured.touched.fake.initiated[-1]["state"] not in text
    assert "verifier" not in text
    assert "authorization_url" not in text


async def test_an_unreadable_store_is_a_503_with_a_code(configured: Harness) -> None:
    from packages.integrations.outlook.memory import InMemoryCalendarStore

    store = configured.runtime.store
    assert isinstance(store, InMemoryCalendarStore)
    store.fail_on = {"*"}

    response = await configured.client.get("/integrations/outlook")

    assert response.status_code == 503
    assert response.json() == {"detail": "store_unavailable"}


async def test_the_cache_is_reported_once_it_has_been_built(configured: Harness) -> None:
    assert (await configured.client.get("/integrations/outlook")).json()["cache_persisted"] is None

    configured.runtime.build_cache()  # no encryption on this fake host: kept in memory only

    assert (await configured.client.get("/integrations/outlook")).json()["cache_persisted"] is False
