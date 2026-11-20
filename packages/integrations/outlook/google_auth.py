"""Google Desktop OAuth with bounded, single-use PKCE and encrypted refresh tokens."""

import base64
import hashlib
import json
import secrets
from collections.abc import Mapping
from datetime import datetime, timedelta
from pathlib import Path
from typing import Protocol
from urllib.parse import urlencode
from uuid import NAMESPACE_URL, UUID, uuid5

import httpx
from msal_extensions.persistence import PersistenceNotFound  # pyright: ignore[reportMissingTypeStubs]
from pydantic import BaseModel, Field, SecretStr, TypeAdapter

from packages.core.clock import utc_now
from packages.integrations.outlook.auth import SignInOutcome, platform_persistence
from packages.integrations.outlook.models import AccountStatus, CalendarAccount
from packages.integrations.outlook.provider import CalendarProviderError, SignInExpiredError
from packages.integrations.outlook.store import CalendarStore

GOOGLE_CALLBACK_PATH = "/integrations/google/callback"
GOOGLE_REDIRECT_URI = "http://127.0.0.1:8766" + GOOGLE_CALLBACK_PATH
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105, public OAuth endpoint
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
SCOPES = (
    "openid",
    "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
    "https://www.googleapis.com/auth/calendar.events.readonly",
)
PENDING_TTL = timedelta(minutes=10)


class TokenPersistence(Protocol):
    def save(self, content: str) -> None: ...
    def load(self) -> str: ...


class _Token(BaseModel):
    access_token: SecretStr
    refresh_token: SecretStr | None = None
    token_type: str
    scope: str = ""


class _Identity(BaseModel):
    sub: str = Field(min_length=1, max_length=255, pattern=r"^[A-Za-z0-9_-]+$")


class GoogleSignIn:
    def __init__(
        self,
        client_id: str,
        client_secret: SecretStr,
        store: CalendarStore,
        http: httpx.AsyncClient,
        persistence: TokenPersistence,
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._store = store
        self._http = http
        self._persistence = persistence
        self._pending: dict[str, tuple[datetime, str, str]] = {}

    def start(self, label: str) -> str:
        now = utc_now()
        self._pending = {
            state: attempt for state, attempt in self._pending.items() if attempt[0] > now
        }
        if len(self._pending) >= 8:
            raise CalendarProviderError
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        self._pending[state] = (now + PENDING_TTL, verifier, label)
        query = urlencode(
            {
                "client_id": self._client_id,
                "redirect_uri": GOOGLE_REDIRECT_URI,
                "response_type": "code",
                "scope": " ".join(SCOPES),
                "state": state,
                "code_challenge": challenge.decode().rstrip("="),
                "code_challenge_method": "S256",
                "access_type": "offline",
                "prompt": "consent select_account",
            }
        )
        return f"{AUTH_URL}?{query}"

    async def _exchange(self, parameters: dict[str, str]) -> _Token:
        try:
            response = await self._http.post(
                TOKEN_URL,
                data={
                    "client_id": self._client_id,
                    "client_secret": self._client_secret.get_secret_value(),
                    **parameters,
                },
                follow_redirects=False,
            )
            if response.status_code in {400, 401}:
                raise SignInExpiredError
            if response.status_code != 200:
                raise CalendarProviderError
            token = _Token.model_validate_json(response.content)
            if token.token_type.lower() != "bearer":
                raise CalendarProviderError
            return token
        except CalendarProviderError:
            raise
        except Exception:
            raise CalendarProviderError from None

    def _read_tokens(self) -> dict[str, str]:
        try:
            raw = self._persistence.load()
        except (FileNotFoundError, PersistenceNotFound):
            return {}
        return TypeAdapter(dict[str, str]).validate_json(raw)

    async def complete(self, params: Mapping[str, str]) -> SignInOutcome:
        pending = self._pending.pop(params.get("state", ""), None)
        code = params.get("code", "")
        if pending is None or pending[0] <= utc_now() or "error" in params or not code:
            return SignInOutcome("failed")
        if len(code) > 4096:
            return SignInOutcome("failed")
        try:
            token = await self._exchange(
                {
                    "grant_type": "authorization_code",
                    "code": code,
                    "code_verifier": pending[1],
                    "redirect_uri": GOOGLE_REDIRECT_URI,
                }
            )
            if token.refresh_token is None or not set(SCOPES) <= set(token.scope.split()):
                return SignInOutcome("failed")
            response = await self._http.get(
                USERINFO_URL,
                headers={"Authorization": "Bearer " + token.access_token.get_secret_value()},
                follow_redirects=False,
            )
            if response.status_code != 200:
                return SignInOutcome("failed")
            identity = _Identity.model_validate_json(response.content)
            account_id = uuid5(NAMESPACE_URL, "sivart:google:" + identity.sub)
            tokens = self._read_tokens()
            tokens[str(account_id)] = token.refresh_token.get_secret_value()
            self._persistence.save(json.dumps(tokens))
            now = utc_now()
            if await self._store.get_account(account_id) is None:
                await self._store.add_account(
                    CalendarAccount(
                        id=account_id,
                        provider="google",
                        label=pending[2],
                        tenant_kind="unknown",
                        status=AccountStatus.CONNECTED,
                    ),
                    msal_account_id=None,
                    at=now,
                )
            else:
                await self._store.set_account_status(account_id, AccountStatus.CONNECTED, at=now)
            return SignInOutcome("connected")
        except Exception:
            return SignInOutcome("failed")

    async def access_token(self, account_id: UUID) -> str:
        try:
            token = self._read_tokens().get(str(account_id))
        except Exception:
            raise CalendarProviderError from None
        if token is None:
            raise SignInExpiredError
        refreshed = await self._exchange({"grant_type": "refresh_token", "refresh_token": token})
        return refreshed.access_token.get_secret_value()

    async def disconnect(self, account_id: UUID) -> None:
        tokens = self._read_tokens()
        if tokens.pop(str(account_id), None) is not None:
            self._persistence.save(json.dumps(tokens))
        await self._store.disconnect_account(account_id, at=utc_now())


class _MemoryTokens:
    """Refresh tokens held only in this process: a restart means signing in again."""

    def __init__(self) -> None:
        self._content: str | None = None

    def save(self, content: str) -> None:
        self._content = content

    def load(self) -> str:
        if self._content is None:
            raise FileNotFoundError
        return self._content


def google_persistence(directory: Path) -> TokenPersistence:
    """Encrypted by the platform, or in memory where there is none; never plaintext on disk."""
    try:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        return platform_persistence(str(directory / "google-calendar.tokens"))
    except Exception:
        return _MemoryTokens()
