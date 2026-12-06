"""The calendar owner routes end to end over ASGI, with fake providers and in-memory stores.

Covers the three acceptance checks of the feature: an Outlook and a Google connection show events
together in one month; a second account of a provider can be connected; disconnecting one leaves
the others working. Plus auth, budgets, reconnect, calendars, months, validation and text limits.
"""

import json
import socket
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr

from apps.api import calendar_routes
from apps.api.calendar_routes import MAX_TEXT, build_calendar_router
from apps.api.calendar_runtime import CalendarFactories, CalendarRuntime
from packages.calendar.auth.google import SCOPES as GOOGLE_SCOPES
from packages.calendar.auth.google import TOKEN_URL, USERINFO_URL
from packages.calendar.models import CalendarSource, ConnectionStatus, Provider
from packages.calendar.provider import ProviderError, ReconnectRequiredError
from packages.calendar.providers.demo import HOSTILE_TITLE
from packages.calendar.service import MonthService
from packages.core.settings import OUTLOOK_CALLBACK_PATH, Settings
from tests.calendar_rig import (
    CLIENT_ID,
    NOW,
    OWNER,
    FakeMsal,
    Files,
    Gated,
    Scripted,
    add_connection,
    gated,
    granted,
    timed,
)
from tests.fakes import owner_access

TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
NOV_3 = datetime(2026, 11, 3, 15, tzinfo=UTC)


def signed_url(response: httpx.Response) -> str:
    url = response.json()["authorization_url"]
    assert isinstance(url, str)
    return url


def state_of(response: httpx.Response) -> str:
    return parse_qs(urlsplit(signed_url(response)).query)["state"][0]


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class GoogleServer:
    """Google's token and userinfo endpoints for the sign-in; the calendar API is scripted."""

    def __init__(self) -> None:
        self.sub = "google-sub-1"
        self.email = "me@gmail.com"

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if str(request.url) == TOKEN_URL:
            return httpx.Response(
                200,
                json={
                    "access_token": "a",
                    "refresh_token": f"r-{self.sub}",  # pragma: allowlist secret
                    "token_type": "Bearer",
                    "scope": " ".join(GOOGLE_SCOPES),
                },
            )
        if str(request.url) == USERINFO_URL:
            return httpx.Response(
                200, json={"sub": self.sub, "email": self.email, "email_verified": True}
            )
        return httpx.Response(200)


@dataclass
class Harness:
    client: httpx.AsyncClient
    rig: Gated
    runtime: CalendarRuntime
    msal: FakeMsal
    google: GoogleServer
    authorities: list[str] = field(default_factory=lambda: list[str]())

    async def connect_outlook(self, uid: str, email: str, label: str = "Work") -> UUID:
        self.msal.exchange = granted(uid, email=email)
        response = await self.client.post("/calendar/connections/outlook", json={"label": label})
        assert response.status_code == 200, response.text
        state = state_of(response)
        assert self.runtime.microsoft is not None
        outcome = await self.runtime.microsoft.complete({"code": "c", "state": state})
        assert outcome.connection_id is not None
        return outcome.connection_id

    async def connect_google(self, sub: str, email: str, label: str = "Gmail") -> UUID:
        self.google.sub, self.google.email = sub, email
        response = await self.client.post("/calendar/connections/google", json={"label": label})
        assert response.status_code == 200, response.text
        state = state_of(response)
        assert self.runtime.google is not None
        outcome = await self.runtime.google.complete({"code": "c", "state": state})
        assert outcome.connection_id is not None
        return outcome.connection_id

    def serve(self, connection_id: UUID, *events: Any) -> Scripted:
        provider = Scripted()
        provider.by_calendar["primary"] = list(events)
        self.rig.providers[connection_id] = provider
        return provider

    async def month(self, month: str = "2026-11", **params: Any) -> httpx.Response:
        return await self.client.get(f"/calendar/months/{month}", params=params)


def no_encryption(_location: str) -> Any:
    raise RuntimeError("no encryption on this host")


@asynccontextmanager
async def harness(
    settings: Settings,
    persistence: Callable[[str], Any] = no_encryption,
) -> AsyncGenerator[Harness]:
    rig = gated()
    msal, google = FakeMsal(), GoogleServer()
    authorities: list[str] = []

    def build_msal(_client_id: str, authority: str, _cache: Any) -> FakeMsal:
        authorities.append(authority)
        return msal

    runtime = CalendarRuntime(
        settings=settings,
        store=rig.store,
        clock=lambda: NOW,
        factories=CalendarFactories(
            persistence=persistence,
            msal=build_msal,
            http=lambda: httpx.AsyncClient(transport=httpx.MockTransport(google)),
            google_port=free_port(),
        ),
    )
    stop = await runtime.start()
    app = FastAPI()
    app.include_router(
        build_calendar_router(
            access=owner_access(TOKEN),
            store=rig.store,
            runtime=runtime,
            months=MonthService(
                store=rig.store,
                gate=rig.gate,
                executor=rig.executor,
                owner_id=OWNER,
                clock=lambda: NOW,
            ),
            clock=lambda: NOW,
            demo_enabled=True,
        )
    )
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    try:
        async with client:
            yield Harness(client, rig, runtime, msal, google, authorities)
    finally:
        await stop()


@pytest.fixture
async def h() -> AsyncIterator[Harness]:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        outlook_client_id=CLIENT_ID,
        outlook_redirect_uri=f"http://127.0.0.1:{free_port()}{OUTLOOK_CALLBACK_PATH}",
        google_calendar_client_id="desktop-client",
        google_calendar_client_secret=SecretStr("desktop-secret"),
    )
    async with harness(settings) as built:
        yield built


# --- the acceptance checks ------------------------------------------------------------------------


async def test_one_outlook_and_one_google_account_show_events_together(h: Harness) -> None:
    work = await h.connect_outlook("uid-work", "me@contoso.com")
    gmail = await h.connect_google("sub-1", "me@gmail.com")
    h.serve(work, timed("standup", NOV_3, meeting_link="https://teams.microsoft.com/l/x"))
    h.serve(gmail, timed("dentist", NOV_3 + timedelta(hours=2), location=None))

    body = (await h.month()).json()

    assert [(e["title"], e["connection_id"]) for e in body["events"]] == [
        ("Meeting", str(work)),
        ("Meeting", str(gmail)),
    ]
    assert body["events"][0]["meeting_link"] == "https://teams.microsoft.com/l/x"
    assert {c["state"] for c in body["connections"]} == {"fetched"}
    listed = (await h.client.get("/calendar/connections")).json()["connections"]
    assert {(c["provider"], c["email"]) for c in listed} == {
        ("outlook", "me@contoso.com"),
        ("google", "me@gmail.com"),
    }


@pytest.mark.parametrize("provider", ["outlook", "google"])
async def test_a_second_account_from_the_same_provider_can_be_connected(
    h: Harness, provider: Provider
) -> None:
    if provider == "outlook":
        first = await h.connect_outlook("uid-1", "one@contoso.com")
        second = await h.connect_outlook("uid-2", "two@fabrikam.com", label="Client")
    else:
        first = await h.connect_google("sub-1", "one@gmail.com")
        second = await h.connect_google("sub-2", "me@company.example", label="Workspace")
    h.serve(first, timed("a", NOV_3))
    h.serve(second, timed("b", NOV_3))

    body = (await h.month()).json()

    assert first != second
    assert {e["connection_id"] for e in body["events"]} == {str(first), str(second)}


async def test_disconnecting_one_account_leaves_the_others_working(h: Harness) -> None:
    work = await h.connect_outlook("uid-work", "me@contoso.com")
    gmail = await h.connect_google("sub-1", "me@gmail.com")
    h.serve(work, timed("w", NOV_3))
    h.serve(gmail, timed("g", NOV_3))
    await h.month()

    removed = await h.client.delete(f"/calendar/connections/{work}")

    assert removed.json() == {"connection_id": str(work), "status": "removed"}
    body = (await h.month()).json()
    assert {e["connection_id"] for e in body["events"]} == {str(gmail)}
    assert [
        c["id"] for c in (await h.client.get("/calendar/connections")).json()["connections"]
    ] == [str(gmail)]
    assert (await h.client.delete(f"/calendar/connections/{work}")).status_code == 200  # again


# --- isolation, reconnect and states --------------------------------------------------------------


async def test_an_expired_account_says_so_and_the_others_still_show(h: Harness) -> None:
    work = await h.connect_outlook("uid-work", "me@contoso.com")
    gmail = await h.connect_google("sub-1", "me@gmail.com")
    broken = h.serve(work)
    broken.list_error = ReconnectRequiredError()
    h.serve(gmail, timed("g", NOV_3))

    body = (await h.month()).json()

    states = {c["connection_id"]: c["state"] for c in body["connections"]}
    assert states == {str(work): "needs_sign_in", str(gmail): "fetched"}
    assert [e["connection_id"] for e in body["events"]] == [str(gmail)]
    listed = {
        c["id"]: c for c in (await h.client.get("/calendar/connections")).json()["connections"]
    }
    assert listed[str(work)]["needs_sign_in"] is True
    assert listed[str(work)]["status"] == "reconnect_required"


async def test_a_provider_outage_is_reported_per_connection(h: Harness) -> None:
    gmail = await h.connect_google("sub-1", "me@gmail.com")
    down = h.serve(gmail)
    down.list_error = ProviderError()

    body = (await h.month()).json()

    assert body["connections"][0]["state"] == "failed"
    assert body["connections"][0]["outcome"] == "unavailable"


async def test_reconnect_uses_the_confirmed_email_as_the_hint_and_revives_the_account(
    h: Harness,
) -> None:
    work = await h.connect_outlook("uid-work", "me@contoso.com")
    await h.rig.store.update_connection(work, at=NOW, status=ConnectionStatus.RECONNECT_REQUIRED)

    started = await h.client.post(f"/calendar/connections/{work}/reconnect")

    assert started.status_code == 200
    assert h.msal.initiated[-1]["login_hint"] == "me@contoso.com"
    state = state_of(started)
    assert h.runtime.microsoft is not None
    outcome = await h.runtime.microsoft.complete({"code": "c", "state": state})
    assert outcome.connection_id == work
    revived = await h.rig.store.get_connection(work)
    assert revived is not None
    assert revived.status is ConnectionStatus.CONNECTED


async def test_google_reconnect_sends_its_hint_too(h: Harness) -> None:
    gmail = await h.connect_google("sub-1", "me@gmail.com")
    started = await h.client.post(f"/calendar/connections/{gmail}/reconnect")
    query = parse_qs(urlsplit(signed_url(started)).query)
    assert query["login_hint"] == ["me@gmail.com"]
    assert urlsplit(signed_url(started)).hostname == "accounts.google.com"


async def test_a_connect_request_can_carry_an_email_hint(h: Harness) -> None:
    await h.client.post(
        "/calendar/connections/outlook", json={"label": "W", "login_hint": "Ana@Contoso.com"}
    )
    assert h.msal.initiated[-1]["login_hint"] == "ana@contoso.com"


async def test_demo_and_icloud_connections_cannot_be_reconnected(h: Harness) -> None:
    demo = await add_connection(h.rig.store, "demo")
    response = await h.client.post(f"/calendar/connections/{demo.id}/reconnect")
    assert response.json() == {"detail": "reconnect_not_supported"}


# --- providers, calendars, demo -------------------------------------------------------------------


async def test_providers_say_what_is_configured_and_how_tokens_are_kept(h: Harness) -> None:
    body = (await h.client.get("/calendar/providers")).json()
    assert body["outlook"]["configured"]
    assert body["outlook"]["sign_in_available"]
    assert body["google"]["configured"]
    assert body["google"]["sign_in_available"]
    assert body["outlook"]["tokens"] == "encryption_unavailable"
    assert body["google"]["tokens"] == "memory_only"
    assert body["demo_enabled"] is True


async def test_calendars_can_be_listed_and_turned_on(h: Harness) -> None:
    gmail = await h.connect_google("sub-1", "me@gmail.com")
    provider = h.serve(gmail)
    provider.listing = {"primary": True, "family": False}
    provider.by_calendar["family"] = [timed("f", NOV_3)]
    await h.month()

    listed = (await h.client.get(f"/calendar/connections/{gmail}/calendars")).json()
    assert listed["loaded"] is True
    family = next(c for c in listed["calendars"] if c["name"] == "Family")
    assert family["enabled"] is False

    switched = await h.client.patch(
        f"/calendar/connections/{gmail}/calendars/{family['id']}", json={"enabled": True}
    )
    assert switched.json() == {"id": family["id"], "enabled": True}
    refreshed = await h.client.post(
        "/calendar/months/2026-11/refresh", json={"idempotency_key": "press-1"}
    )
    assert refreshed.json()["connections"][0]["state"] == "fetched"
    assert [e["calendar_id"] for e in (await h.month()).json()["events"]] == [family["id"]]


async def test_a_calendar_of_another_connection_is_unknown(h: Harness) -> None:
    mine = await add_connection(h.rig.store)
    theirs = await add_connection(h.rig.store)
    h.serve(theirs.id)
    await h.month()
    (their_calendar,) = await h.rig.store.list_sources(theirs.id)
    response = await h.client.patch(
        f"/calendar/connections/{mine.id}/calendars/{their_calendar.id}", json={"enabled": False}
    )
    assert response.json() == {"detail": "unknown_calendar"}


async def test_a_demo_connection_is_idempotent_by_key(h: Harness) -> None:
    body = {"label": "Sample", "idempotency_key": "demo-1"}
    first = await h.client.post("/calendar/demo-connections", json=body)
    again = await h.client.post("/calendar/demo-connections", json=body)
    assert (first.status_code, again.status_code) == (201, 200)
    assert first.json()["id"] == again.json()["id"]
    assert first.json()["demo"] is True


# --- months: validation, filters, text ------------------------------------------------------------


@pytest.mark.parametrize("month", ["2026-13", "november", "2026-1", "1999-12"])
async def test_a_bad_month_is_refused(h: Harness, month: str) -> None:
    assert (await h.month(month)).json() == {"detail": "invalid_month"}


async def test_a_month_can_be_filtered_to_some_connections(h: Harness) -> None:
    a, b = await add_connection(h.rig.store), await add_connection(h.rig.store)
    h.serve(a.id, timed("a", NOV_3))
    h.serve(b.id, timed("b", NOV_3))
    body = (await h.month(connection_id=str(a.id))).json()
    assert [e["connection_id"] for e in body["events"]] == [str(a.id)]
    assert (await h.month(connection_id=str(uuid4()))).json() == {"detail": "unknown_connection"}


async def test_event_text_is_shown_as_data_capped_and_never_organizer_or_attendees(
    h: Harness,
) -> None:
    conn = await add_connection(h.rig.store)
    long_title = "x" * (MAX_TEXT + 50)
    h.serve(
        conn.id, timed("long", NOV_3, title=long_title), timed("bad", NOV_3, title=HOSTILE_TITLE)
    )
    body = (await h.month()).json()
    titles = {e["provider_event_id"]: e["title"] for e in body["events"]}
    assert len(titles["long"]) == MAX_TEXT
    assert titles["bad"] == HOSTILE_TITLE
    assert all("organizer" not in e and "attendees" not in e for e in body["events"])


async def test_a_refresh_key_must_be_short_and_plain(h: Harness) -> None:
    response = await h.client.post(
        "/calendar/months/2026-11/refresh", json={"idempotency_key": "a:b"}
    )
    assert response.status_code == 422


# --- who may call ---------------------------------------------------------------------------------


async def test_every_route_needs_the_owner(h: Harness) -> None:
    anonymous = httpx.AsyncClient(transport=h.client._transport, base_url="http://test")  # pyright: ignore[reportPrivateUsage]
    async with anonymous:
        for method, path in [
            ("GET", "/calendar/providers"),
            ("GET", "/calendar/connections"),
            ("GET", "/calendar/months/2026-11"),
            ("POST", "/calendar/connections/outlook"),
            ("POST", "/calendar/months/2026-11/refresh"),
        ]:
            assert (await anonymous.request(method, path)).status_code == 401


async def test_an_unconfigured_provider_says_so() -> None:
    rig = gated()
    runtime = CalendarRuntime(settings=Settings(_env_file=None), store=rig.store, clock=lambda: NOW)  # type: ignore[call-arg]
    app = FastAPI()
    app.include_router(
        build_calendar_router(
            access=owner_access(TOKEN),
            store=rig.store,
            runtime=runtime,
            months=MonthService(
                store=rig.store, gate=rig.gate, executor=rig.executor, owner_id=OWNER
            ),
        )
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={"Authorization": f"Bearer {TOKEN}"},
    ) as client:
        outlook = await client.post("/calendar/connections/outlook", json={"label": "W"})
        google = await client.post("/calendar/connections/google", json={"label": "G"})
        providers = (await client.get("/calendar/providers")).json()
    assert outlook.json() == {"detail": "outlook_not_configured"}
    assert google.json() == {"detail": "google_not_configured"}
    assert providers["outlook"]["steps"]
    assert providers["google"]["steps"]


# --- each account answers on its own (Codex P1, #15) ----------------------------------------------


async def test_a_refresh_reports_outcomes_and_never_event_text(h: Harness) -> None:
    conn = await add_connection(h.rig.store)
    h.serve(conn.id, timed("bad", NOV_3, title=HOSTILE_TITLE))

    refreshed = await h.client.post(
        "/calendar/months/2026-11/refresh", json={"idempotency_key": "press-1"}
    )

    assert refreshed.status_code == 200
    assert set(refreshed.json()) == {"month", "connections"}
    assert HOSTILE_TITLE not in refreshed.text
    assert refreshed.json()["connections"][0]["outcome"] == "ok"


async def test_unreadable_calendars_fail_only_that_account(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    bad, good = await add_connection(h.rig.store), await add_connection(h.rig.store)
    h.serve(bad.id, timed("b", NOV_3))
    h.serve(good.id, timed("g", NOV_3))
    real = h.rig.store.list_sources

    async def flaky(connection_id: UUID) -> list[CalendarSource]:
        if connection_id == bad.id:
            raise RuntimeError
        return await real(connection_id)

    monkeypatch.setattr(h.rig.store, "list_sources", flaky)

    body = (await h.month()).json()

    states = {c["connection_id"]: c["state"] for c in body["connections"]}
    assert states == {str(bad.id): "failed", str(good.id): "fetched"}
    assert [e["provider_event_id"] for e in body["events"]] == ["g"]


async def test_the_event_cap_is_per_account_so_a_busy_one_cannot_crowd_out_another(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(calendar_routes, "MAX_EVENTS", 2)
    busy, quiet = await add_connection(h.rig.store), await add_connection(h.rig.store)
    h.serve(busy.id, *(timed(f"b{i}", NOV_3 + timedelta(hours=i)) for i in range(5)))
    h.serve(quiet.id, timed("q", NOV_3))

    body = (await h.month()).json()

    shown = [e["provider_event_id"] for e in body["events"]]
    assert shown.count("q") == 1
    assert len([e for e in shown if e.startswith("b")]) == 2
    truncated = {c["connection_id"]: c["truncated"] for c in body["connections"]}
    assert truncated == {str(busy.id): True, str(quiet.id): False}
    assert body["truncated"] is True


# --- sign-in app credentials pasted into Integrations (ADR 0008) -----------------------------

GUID = "0f1e2d3c-4b5a-4968-8776-655443322110"
GOOGLE_ID = "1234567890-abcdefghijklmnop.apps.googleusercontent.com"
GOOGLE_SECRET = "GOCSPX-abcdefgh_ijkl-mnop"  # pragma: allowlist secret
SECRETS = (GUID, GOOGLE_ID, GOOGLE_SECRET)


def bare_settings(directory: Any) -> Settings:
    """Nothing in `.env`: both providers start unconfigured. Tokens go to a throwaway folder."""
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        outlook_redirect_uri=f"http://127.0.0.1:{free_port()}{OUTLOOK_CALLBACK_PATH}",
        outlook_token_cache_dir=str(directory),
    )


@pytest.fixture
async def bare(tmp_path: Any) -> AsyncIterator[Harness]:
    async with harness(bare_settings(tmp_path), Files()) as built:
        yield built


async def providers_of(h: Harness) -> dict[str, Any]:
    body: Any = (await h.client.get("/calendar/providers")).json()
    assert isinstance(body, dict)
    return body  # type: ignore[no-any-return]


async def save(h: Harness, provider: str, **body: Any) -> httpx.Response:
    return await h.client.put(f"/calendar/providers/{provider}/credentials", json=body)


async def test_an_unconfigured_provider_says_what_to_register_and_where(bare: Harness) -> None:
    body = await providers_of(bare)

    assert body["outlook"]["configured"] is False
    assert body["outlook"]["source"] is None
    assert body["outlook"]["redirect_uri"].endswith(OUTLOOK_CALLBACK_PATH)
    assert body["google"]["configured"] is False
    assert body["google"]["source"] is None


async def test_saving_an_entra_id_turns_outlook_on_without_a_restart(bare: Harness) -> None:
    saved = await save(bare, "outlook", client_id=GUID)

    assert saved.status_code == 200, saved.text
    view = saved.json()
    assert (view["configured"], view["source"], view["sign_in_available"]) == (True, "saved", True)
    assert view["credentials"] == "encrypted"
    started = await bare.client.post("/calendar/connections/outlook", json={"label": "Work"})
    assert started.status_code == 200
    assert signed_url(started).startswith("https://login.microsoftonline.com/")


async def test_saving_a_google_pair_turns_google_on_without_a_restart(bare: Harness) -> None:
    saved = await save(bare, "google", client_id=GOOGLE_ID, client_secret=GOOGLE_SECRET)

    assert saved.status_code == 200, saved.text
    view = saved.json()
    assert (view["configured"], view["source"], view["sign_in_available"]) == (True, "saved", True)
    started = await bare.client.post("/calendar/connections/google", json={"label": "Gmail"})
    assert started.status_code == 200
    assert signed_url(started).startswith("https://accounts.google.com/")


async def test_a_saved_provider_signs_an_account_in_and_shows_its_events(bare: Harness) -> None:
    await save(bare, "outlook", client_id=GUID)

    work = await bare.connect_outlook("uid-work", "me@contoso.com")
    bare.serve(work, timed("standup", NOV_3))

    body = (await bare.month()).json()
    assert [e["connection_id"] for e in body["events"]] == [str(work)]


@pytest.mark.parametrize(
    ("provider", "body"),
    [
        ("outlook", {"client_id": "not-a-guid"}),
        ("outlook", {"client_id": GUID, "extra": "field"}),
        ("outlook", {"client_id": 7}),
        ("outlook", {}),
        ("outlook", {"client_id": f"{GUID}/../x"}),
        ("google", {"client_id": GOOGLE_ID}),
        ("google", {"client_id": "desktop-client", "client_secret": GOOGLE_SECRET}),
        ("google", {"client_id": GOOGLE_ID, "client_secret": "has a space inside"}),
        ("google", {"client_id": GOOGLE_ID, "client_secret": GOOGLE_SECRET, "extra": 1}),
    ],
)
async def test_bad_credentials_are_refused_with_a_code_and_save_nothing(
    bare: Harness, provider: str, body: dict[str, Any]
) -> None:
    response = await save(bare, provider, **body)

    assert response.status_code == 422
    assert response.json() == {"detail": "invalid_credentials"}
    assert (await providers_of(bare))[provider]["configured"] is False


@pytest.mark.parametrize("raw", [b"not json", b"[]", b'"text"', b"x" * 5000, b""])
async def test_a_body_that_is_not_a_small_json_object_is_refused(bare: Harness, raw: bytes) -> None:
    response = await bare.client.put(
        "/calendar/providers/google/credentials",
        content=raw,
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 422
    assert response.json() == {"detail": "invalid_credentials"}


async def test_no_response_ever_echoes_a_submitted_value(bare: Harness) -> None:
    responses = [
        await save(
            bare, "google", client_id=GOOGLE_ID, client_secret="bad secret " + GOOGLE_SECRET
        ),
        await save(bare, "google", client_id=GOOGLE_ID, client_secret=GOOGLE_SECRET),
        await save(bare, "outlook", client_id=GUID),
        await bare.client.get("/calendar/providers"),
        await save(bare, "google", client_id=GOOGLE_ID, client_secret=GOOGLE_SECRET),  # again: 409
        await bare.client.delete("/calendar/providers/google/credentials"),
    ]

    for response in responses:
        for value in SECRETS:
            assert value not in response.text
    assert [r.status_code for r in responses] == [422, 200, 200, 200, 409, 200]


async def test_saving_logs_nothing_that_contains_a_value(bare: Harness) -> None:
    from structlog.testing import capture_logs

    with capture_logs() as logs:
        await save(bare, "google", client_id=GOOGLE_ID, client_secret=GOOGLE_SECRET)
        await save(bare, "outlook", client_id=GUID)
        await save(bare, "outlook", client_id="nope")

    assert SECRETS[0] not in json.dumps(logs, default=str)
    assert SECRETS[1] not in json.dumps(logs, default=str)
    assert SECRETS[2] not in json.dumps(logs, default=str)


async def test_ids_from_env_cannot_be_replaced_or_removed_from_the_page(h: Harness) -> None:
    replace = await save(h, "outlook", client_id=GUID)
    remove = await h.client.delete("/calendar/providers/outlook/credentials")
    replace_google = await save(h, "google", client_id=GOOGLE_ID, client_secret=GOOGLE_SECRET)

    assert (replace.status_code, replace.json()) == (409, {"detail": "configured_in_env"})
    assert (remove.status_code, remove.json()) == (409, {"detail": "configured_in_env"})
    assert (replace_google.status_code, replace_google.json()) == (
        409,
        {"detail": "configured_in_env"},
    )
    assert (await providers_of(h))["outlook"]["source"] == "env"


async def test_saved_ids_are_replaced_by_removing_them_first(bare: Harness) -> None:
    await save(bare, "outlook", client_id=GUID)

    again = await save(bare, "outlook", client_id="11111111-2222-4333-8444-555555555555")

    assert (again.status_code, again.json()) == (409, {"detail": "already_configured"})


async def test_removing_saved_ids_turns_the_provider_off_and_frees_its_port(bare: Harness) -> None:
    await save(bare, "outlook", client_id=GUID)
    port = bare.runtime.settings.outlook_callback_port
    assert port is not None

    removed = await bare.client.delete("/calendar/providers/outlook/credentials")

    assert removed.status_code == 200
    assert (removed.json()["configured"], removed.json()["source"]) == (False, None)
    with socket.socket() as sock:  # the callback listener is gone
        sock.bind(("127.0.0.1", port))
    started = await bare.client.post("/calendar/connections/outlook", json={"label": "Work"})
    assert started.status_code != 200
    assert (await bare.client.delete("/calendar/providers/outlook/credentials")).status_code == 200


async def test_ids_cannot_be_removed_while_an_account_uses_them(bare: Harness) -> None:
    await save(bare, "outlook", client_id=GUID)
    await bare.connect_outlook("uid-work", "me@contoso.com")

    removed = await bare.client.delete("/calendar/providers/outlook/credentials")

    assert (removed.status_code, removed.json()) == (409, {"detail": "accounts_connected"})
    assert (await providers_of(bare))["outlook"]["configured"] is True


async def test_saved_ids_survive_a_restart_when_the_platform_encrypts(tmp_path: Any) -> None:
    files = Files()
    async with harness(bare_settings(tmp_path), files) as first:
        saved = await save(first, "google", client_id=GOOGLE_ID, client_secret=GOOGLE_SECRET)
        assert saved.json()["credentials"] == "encrypted"
        await save(first, "outlook", client_id=GUID)

    async with harness(bare_settings(tmp_path), files) as second:
        body = await providers_of(second)

    assert (body["google"]["configured"], body["google"]["source"]) == (True, "saved")
    assert (body["outlook"]["configured"], body["outlook"]["source"]) == (True, "saved")
    assert body["google"]["sign_in_available"] is True


async def test_without_encryption_saved_ids_are_forgotten_on_restart(tmp_path: Any) -> None:
    async with harness(bare_settings(tmp_path)) as first:  # no_encryption
        saved = await save(first, "outlook", client_id=GUID)
        assert saved.json()["credentials"] == "memory_only"  # this host cannot encrypt: say so
    async with harness(bare_settings(tmp_path)) as second:
        body = await providers_of(second)

    assert body["outlook"]["configured"] is False


async def test_an_id_is_refused_when_env_settings_would_keep_sign_in_off(tmp_path: Any) -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        outlook_authority="https://evil.example/common",
        outlook_token_cache_dir=str(tmp_path),
    )
    async with harness(settings, Files()) as built:
        response = await save(built, "outlook", client_id=GUID)

        assert (response.status_code, response.json()) == (
            409,
            {"detail": "sign_in_settings_invalid"},
        )
        assert (await providers_of(built))["outlook"]["configured"] is False


TENANT = "7c9e6679-7425-40de-944b-e07fc1f90ae7"
AUTHORITY = "https://login.microsoftonline.com"


async def start_outlook(h: Harness) -> None:
    assert (
        await h.client.post("/calendar/connections/outlook", json={"label": "Work"})
    ).status_code == 200


async def test_a_saved_tenant_id_is_the_sign_in_authority(bare: Harness) -> None:
    saved = await save(bare, "outlook", client_id=GUID, tenant=TENANT)

    assert saved.status_code == 200, saved.text
    await start_outlook(bare)
    assert bare.authorities == [f"{AUTHORITY}/{TENANT}"]


@pytest.mark.parametrize("tenant", ["organizations", "consumers", "common", f"  {TENANT.upper()} "])
async def test_a_tenant_can_be_a_directory_id_or_a_named_audience(
    bare: Harness, tenant: str
) -> None:
    assert (await save(bare, "outlook", client_id=GUID, tenant=tenant)).status_code == 200

    await start_outlook(bare)
    assert bare.authorities == [f"{AUTHORITY}/{tenant.strip().lower()}"]


async def test_no_tenant_keeps_the_default_authority(bare: Harness) -> None:
    await save(bare, "outlook", client_id=GUID)

    await start_outlook(bare)
    assert bare.authorities == [f"{AUTHORITY}/common"]


@pytest.mark.parametrize(
    "tenant",
    [
        "",
        "contoso.onmicrosoft.com",
        f"{TENANT}/x",
        "https://evil.example/" + TENANT,
        7,
        None,
        "a b",
    ],
)
async def test_a_bad_tenant_is_refused_and_saves_nothing(bare: Harness, tenant: Any) -> None:
    response = await save(bare, "outlook", client_id=GUID, tenant=tenant)

    assert (response.status_code, response.json()) == (422, {"detail": "invalid_credentials"})
    assert (await providers_of(bare))["outlook"]["configured"] is False


async def test_google_takes_no_tenant(bare: Harness) -> None:
    response = await save(
        bare, "google", client_id=GOOGLE_ID, client_secret=GOOGLE_SECRET, tenant=TENANT
    )

    assert (response.status_code, response.json()) == (422, {"detail": "invalid_credentials"})


async def test_a_saved_tenant_survives_a_restart_and_is_forgotten_on_removal(tmp_path: Any) -> None:
    files = Files()
    async with harness(bare_settings(tmp_path), files) as first:
        await save(first, "outlook", client_id=GUID, tenant=TENANT)
    async with harness(bare_settings(tmp_path), files) as second:
        await start_outlook(second)
        assert second.authorities == [f"{AUTHORITY}/{TENANT}"]
        assert (
            await second.client.delete("/calendar/providers/outlook/credentials")
        ).status_code == 200
        await save(second, "outlook", client_id=GUID)
        await start_outlook(second)
        assert second.authorities[-1] == f"{AUTHORITY}/common"


async def test_an_authority_set_in_env_wins_over_a_saved_tenant(tmp_path: Any) -> None:
    settings = bare_settings(tmp_path).model_copy(
        update={"outlook_authority": f"{AUTHORITY}/organizations"}
    )
    async with harness(settings, Files()) as built:
        assert (await save(built, "outlook", client_id=GUID, tenant=TENANT)).status_code == 200
        await start_outlook(built)

        assert built.authorities == [f"{AUTHORITY}/organizations"]


async def test_the_tenant_is_never_in_a_response_or_a_log(bare: Harness) -> None:
    from structlog.testing import capture_logs

    with capture_logs() as logs:
        responses = [
            await save(bare, "outlook", client_id=GUID, tenant=TENANT),
            await bare.client.get("/calendar/providers"),
            await bare.client.delete("/calendar/providers/outlook/credentials"),
        ]

    for response in responses:
        assert TENANT not in response.text
    assert TENANT not in json.dumps(logs, default=str)
