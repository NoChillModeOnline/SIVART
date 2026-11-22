"""Google sign-in, reconnect, disconnect and tokens against mocked HTTP (ADR 0007)."""

from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from pydantic import SecretStr

from packages.calendar.auth.google import (
    REVOKE_URL,
    SCOPES,
    TOKEN_URL,
    USERINFO_URL,
    GoogleSignIn,
    google_connection_id,
)
from packages.calendar.auth.signins import PendingSignIns, SignInAttempts, SignInRequest
from packages.calendar.auth.tokens import RefreshTokenVault
from packages.calendar.memory import InMemoryCalendarStore
from packages.calendar.models import ConnectionStatus
from packages.calendar.provider import ReconnectRequiredError
from tests.calendar_rig import Clock

REDIRECT = "http://127.0.0.1:8766/integrations/google/callback"


class Google:
    """A scripted Google: who signs in next, what the token endpoint says, what was asked."""

    def __init__(self) -> None:
        self.sub = "sub-one"
        self.email = "one@gmail.com"
        self.verified = True
        self.scope = " ".join(SCOPES)
        self.refresh_status = 200
        self.give_refresh = True
        self.posted: list[dict[str, list[str]]] = []
        self.revoked: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == TOKEN_URL:
            fields = parse_qs(request.content.decode())
            self.posted.append(fields)
            if fields["grant_type"] == ["refresh_token"] and self.refresh_status != 200:
                return httpx.Response(self.refresh_status, json={"error": "invalid_grant"})
            body: dict[str, Any] = {"access_token": "access-1", "token_type": "Bearer"}
            if fields["grant_type"] == ["authorization_code"]:
                body["scope"] = self.scope
                if self.give_refresh:
                    body["refresh_token"] = f"refresh-for-{self.sub}"  # pragma: allowlist secret
            return httpx.Response(200, json=body)
        if url == USERINFO_URL:
            return httpx.Response(
                200, json={"sub": self.sub, "email": self.email, "email_verified": self.verified}
            )
        if url == REVOKE_URL:
            self.revoked.append(parse_qs(request.content.decode())["token"][0])
            return httpx.Response(200)
        return httpx.Response(404)


class Harness:
    def __init__(self) -> None:
        self.google = Google()
        self.store = InMemoryCalendarStore()
        self.clock = Clock()
        self.vault = RefreshTokenVault(None)
        self.http = httpx.AsyncClient(transport=httpx.MockTransport(self.google))
        self.attempts = SignInAttempts(self.clock)
        self.signin = GoogleSignIn(
            client_id="desktop-client",
            client_secret=SecretStr("desktop-secret"),
            store=self.store,
            http=self.http,
            vault=self.vault,
            pending=PendingSignIns(self.clock),
            attempts=self.attempts,
            redirect_uri=REDIRECT,
            clock=self.clock,
        )

    async def start(self, **kwargs: Any) -> dict[str, list[str]]:
        started = await self.signin.start(SignInRequest(label="Google", **kwargs))
        return parse_qs(urlsplit(started.authorization_url).query)

    async def connect(self, **kwargs: Any) -> str:
        params = await self.start(**kwargs)
        outcome = await self.signin.complete({"state": params["state"][0], "code": "c"})
        return outcome.status


@pytest.fixture
async def h() -> Any:
    harness = Harness()
    yield harness
    await harness.http.aclose()


async def test_the_consent_url_uses_pkce_offline_access_the_chooser_and_a_hint(h: Harness) -> None:
    params = await h.start(login_hint="One@Gmail.com")
    assert params["redirect_uri"] == [REDIRECT]
    assert params["code_challenge_method"] == ["S256"]
    assert params["access_type"] == ["offline"]
    assert params["prompt"] == ["consent select_account"]
    assert params["login_hint"] == ["one@gmail.com"]
    assert set(params["scope"][0].split()) == set(SCOPES)
    assert not any("calendar " in s or s.endswith("/calendar") for s in SCOPES)  # no write scope


async def test_a_sign_in_stores_a_connection_with_its_verified_email(h: Harness) -> None:
    assert await h.connect() == "connected"
    (connection,) = await h.store.list_connections()
    assert connection.id == google_connection_id("sub-one")
    assert (connection.provider, connection.email) == ("google", "one@gmail.com")
    assert h.vault.get(str(connection.id)) == "refresh-for-sub-one"
    exchange = h.google.posted[0]
    assert "code_verifier" in exchange
    assert exchange["redirect_uri"] == [REDIRECT]


async def test_an_unverified_email_is_not_shown(h: Harness) -> None:
    h.google.verified = False
    await h.connect()
    (connection,) = await h.store.list_connections()
    assert connection.email is None


async def test_a_gmail_and_a_workspace_account_are_two_connections(h: Harness) -> None:
    await h.connect()
    h.google.sub, h.google.email = "sub-two", "me@company.example"
    await h.connect()
    emails = sorted(c.email or "" for c in await h.store.list_connections())
    assert emails == ["me@company.example", "one@gmail.com"]


async def test_reconnecting_the_same_account_revives_it_and_refreshes_its_email(h: Harness) -> None:
    await h.connect()
    (connection,) = await h.store.list_connections()
    await h.store.update_connection(
        connection.id, at=h.clock(), status=ConnectionStatus.RECONNECT_REQUIRED
    )
    h.google.email = "renamed@gmail.com"
    await h.connect(login_hint="one@gmail.com")
    (again,) = await h.store.list_connections()
    assert again.id == connection.id
    assert (again.status, again.email) == (ConnectionStatus.CONNECTED, "renamed@gmail.com")


async def test_an_unticked_calendar_permission_is_consent_required(h: Harness) -> None:
    h.google.scope = "openid email"
    assert await h.connect() == "consent_required"
    assert await h.store.list_connections() == []


async def test_no_refresh_token_is_a_failure_that_stores_nothing(h: Harness) -> None:
    h.google.give_refresh = False
    assert await h.connect() == "failed"
    assert await h.store.list_connections() == []


@pytest.mark.parametrize(
    ("params", "status"),
    [
        ({"error": "access_denied"}, "abandoned"),
        ({"error": "server_error"}, "failed"),
        ({}, "failed"),
        ({"code": "x" * 5000}, "failed"),
        ({"state": "not-ours", "code": "c"}, "rejected"),
    ],
)
async def test_bad_redirects_end_without_a_connection(
    h: Harness, params: dict[str, str], status: str
) -> None:
    state = (await h.start())["state"][0]
    assert (await h.signin.complete({"state": state, **params})).status == status
    assert await h.store.list_connections() == []


async def test_a_state_is_single_use(h: Harness) -> None:
    state = (await h.start())["state"][0]
    assert (await h.signin.complete({"state": state, "code": "c"})).status == "connected"
    assert (await h.signin.complete({"state": state, "code": "c"})).status == "rejected"


async def test_access_tokens_come_from_the_stored_refresh_token(h: Harness) -> None:
    await h.connect()
    (connection,) = await h.store.list_connections()
    assert await h.signin.access_token(connection.id) == "access-1"
    assert h.google.posted[-1]["refresh_token"] == ["refresh-for-sub-one"]


async def test_a_revoked_refresh_token_means_reconnect(h: Harness) -> None:
    await h.connect()
    (connection,) = await h.store.list_connections()
    h.google.refresh_status = 400
    with pytest.raises(ReconnectRequiredError):
        await h.signin.access_token(connection.id)


async def test_disconnecting_one_account_revokes_and_forgets_only_its_token(h: Harness) -> None:
    await h.connect()
    h.google.sub = "sub-two"
    await h.connect()
    first, second = google_connection_id("sub-one"), google_connection_id("sub-two")

    await h.signin.disconnect(first)

    assert h.google.revoked == ["refresh-for-sub-one"]
    assert h.vault.get(str(first)) is None
    with pytest.raises(ReconnectRequiredError):
        await h.signin.access_token(first)
    assert await h.signin.access_token(second) == "access-1"
    gone = await h.store.get_connection(first)
    assert gone is not None
    assert gone.status is ConnectionStatus.DISCONNECTED


async def test_nothing_secret_is_in_reprs(h: Harness) -> None:
    started = await h.signin.start(SignInRequest(label="G"))
    everything = repr(started) + repr(h.attempts.recent()) + repr(h.signin)
    assert "desktop-secret" not in everything
    assert "state=" not in everything
