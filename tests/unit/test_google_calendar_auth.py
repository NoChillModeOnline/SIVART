from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from pydantic import SecretStr

from packages.integrations.outlook.google_auth import (
    GOOGLE_REDIRECT_URI,
    SCOPES,
    TOKEN_URL,
    USERINFO_URL,
    GoogleSignIn,
)
from packages.integrations.outlook.memory import InMemoryCalendarStore
from packages.integrations.outlook.models import AccountStatus
from packages.integrations.outlook.provider import SignInExpiredError


class MemoryTokens:
    data: str | None = None

    def load(self) -> str:
        if self.data is None:
            raise FileNotFoundError
        return self.data

    def save(self, content: str) -> None:
        self.data = content


@pytest.mark.asyncio
async def test_google_consent_is_single_use_and_refresh_is_per_account() -> None:
    exchanges: list[dict[str, list[str]]] = []

    def google(request: httpx.Request) -> httpx.Response:
        if str(request.url) == TOKEN_URL:
            fields = parse_qs(request.content.decode())
            exchanges.append(fields)
            payload = {"access_token": "mock-access", "token_type": "Bearer"}
            if fields["grant_type"] == ["authorization_code"]:
                payload["refresh_token"] = "mock-refresh"
                payload["scope"] = " ".join(SCOPES)
            return httpx.Response(200, json=payload)
        assert str(request.url) == USERINFO_URL
        assert request.headers["Authorization"] == "Bearer mock-access"
        return httpx.Response(200, json={"sub": "google-test-account"})

    store = InMemoryCalendarStore()
    async with httpx.AsyncClient(transport=httpx.MockTransport(google)) as http:
        oauth = GoogleSignIn(
            "desktop-client", SecretStr("mock-client-secret"), store, http, MemoryTokens()
        )
        url = urlsplit(oauth.start("Google work"))
        params = parse_qs(url.query)
        assert url.hostname == "accounts.google.com"
        assert params["redirect_uri"] == [GOOGLE_REDIRECT_URI]
        assert params["code_challenge_method"] == ["S256"]
        assert params["access_type"] == ["offline"]
        assert params["scope"] == [" ".join(SCOPES)]
        callback = {"state": params["state"][0], "code": "mock-code"}
        assert (await oauth.complete(callback)).status == "connected"
        assert (await oauth.complete(callback)).status == "failed"
        assert len(exchanges) == 1
        assert "code_verifier" in exchanges[0]
        account = (await store.list_accounts())[0]
        assert account.provider == "google"
        assert await oauth.access_token(account.id) == "mock-access"
        assert exchanges[-1]["refresh_token"] == ["mock-refresh"]
        await oauth.disconnect(account.id)
        removed = await store.get_account(account.id)
        assert removed is not None
        assert removed.status is AccountStatus.DISCONNECTED
        with pytest.raises(SignInExpiredError):
            await oauth.access_token(account.id)
