"""Google sign-in (Gmail and Google Workspace) and access tokens for the Calendar API.

A Google Cloud *Desktop app* OAuth client, the authorization-code flow with PKCE and a loopback
redirect. `prompt=consent select_account` always shows the account chooser (so a second account
can be added) and returns a refresh token. A confirmed email is offered as `login_hint` on
reconnect. The connection is identified by the OpenID `sub` claim, as a UUID derived from it; the
refresh token is kept in the encrypted `RefreshTokenVault`, never in the database.

Scopes: `openid email` (to show which account this is) plus the two read-only calendar scopes.
"""

import base64
import contextlib
import hashlib
import secrets
from collections.abc import Callable, Mapping
from datetime import datetime
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import httpx
from pydantic import BaseModel, Field, SecretStr

from packages.calendar.auth.signins import (
    SIGN_IN_TTL,
    STATE,
    PendingSignIn,
    PendingSignIns,
    SignInAttempts,
    SignInOutcome,
    SignInRequest,
    SignInStart,
    upsert_connection,
)
from packages.calendar.auth.tokens import RefreshTokenVault
from packages.calendar.models import normalize_email
from packages.calendar.provider import ProviderError, ReconnectRequiredError
from packages.calendar.store import CalendarStore

GOOGLE_CALLBACK_PATH = "/integrations/google/callback"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105, a public endpoint, not a secret
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
SCOPES = (
    "openid",
    "email",
    "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
    "https://www.googleapis.com/auth/calendar.events.readonly",
)
MAX_CODE_LENGTH = 4096


def google_connection_id(sub: str) -> UUID:
    return uuid5(NAMESPACE_URL, "sivart:google:" + sub)


class _Token(BaseModel):
    access_token: SecretStr
    refresh_token: SecretStr | None = None
    token_type: str
    scope: str = ""


class _Identity(BaseModel):
    sub: str = Field(min_length=1, max_length=255, pattern=r"^[A-Za-z0-9_-]+$")
    email: str | None = None
    email_verified: bool = False

    @property
    def confirmed_email(self) -> str | None:
        return normalize_email(self.email) if self.email_verified else None


class GoogleSignIn:
    provider = "google"

    def __init__(
        self,
        *,
        client_id: str,
        client_secret: SecretStr,
        store: CalendarStore,
        http: httpx.AsyncClient,
        vault: RefreshTokenVault,
        pending: PendingSignIns,
        attempts: SignInAttempts,
        redirect_uri: str,
        clock: Callable[[], datetime],
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._store = store
        self._http = http
        self._vault = vault
        self._pending = pending
        self._attempts = attempts
        self._redirect_uri = redirect_uri
        self._clock = clock

    async def start(self, request: SignInRequest) -> SignInStart:
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        query = httpx.QueryParams(
            {
                "client_id": self._client_id,
                "redirect_uri": self._redirect_uri,
                "response_type": "code",
                "scope": " ".join(SCOPES),
                "state": state,
                "code_challenge": challenge.decode().rstrip("="),
                "code_challenge_method": "S256",
                "access_type": "offline",
                "prompt": "consent select_account",
                **({"login_hint": request.hint} if request.hint else {}),
            }
        )
        attempt_id = uuid4()
        self._pending.add(state, PendingSignIn(verifier, request, attempt_id, self._clock()))
        self._attempts.begin(attempt_id, provider="google", label=request.label)
        return SignInStart(f"{AUTH_URL}?{query}", attempt_id, int(SIGN_IN_TTL.total_seconds()))

    async def _exchange(self, parameters: dict[str, str]) -> _Token:
        try:
            response = await self._http.post(
                TOKEN_URL,
                data={
                    "client_id": self._client_id,
                    "client_secret": self._client_secret.get_secret_value(),
                    **parameters,
                },
            )
        except httpx.HTTPError:
            raise ProviderError from None
        if response.status_code in {400, 401}:
            raise ReconnectRequiredError  # invalid_grant: expired, revoked or a bad code
        if response.status_code != 200:
            raise ProviderError
        try:
            token = _Token.model_validate_json(response.content)
        except ValueError:
            raise ProviderError from None
        if token.token_type.lower() != "bearer":
            raise ProviderError
        return token

    async def complete(self, params: Mapping[str, str]) -> SignInOutcome:
        """Finish from the redirect's query. Never raises; reports only how it ended."""
        state = params.get("state")
        if not isinstance(state, str) or STATE.fullmatch(state) is None:
            return SignInOutcome("rejected")
        pending = self._pending.claim(state)
        if pending is None:
            return SignInOutcome("rejected")
        try:
            outcome = await self._finish(pending, params)
        except Exception:
            outcome = SignInOutcome("failed", pending.attempt_id)
        status = "failed" if outcome.status == "rejected" else outcome.status
        self._attempts.finish(pending.attempt_id, status, outcome.connection_id)
        return outcome

    async def _finish(self, pending: PendingSignIn, params: Mapping[str, str]) -> SignInOutcome:
        attempt = pending.attempt_id
        if "error" in params:
            error = params.get("error")
            return SignInOutcome("abandoned" if error == "access_denied" else "failed", attempt)
        code = params.get("code", "")
        if not code or len(code) > MAX_CODE_LENGTH:
            return SignInOutcome("failed", attempt)
        token = await self._exchange(
            {
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": str(pending.secret),
                "redirect_uri": self._redirect_uri,
            }
        )
        granted = set(token.scope.split())
        calendar_scopes = set(SCOPES) - {"openid", "email"}
        if not calendar_scopes <= granted:  # the owner unticked a calendar permission
            return SignInOutcome("consent_required", attempt)
        if token.refresh_token is None:
            return SignInOutcome("failed", attempt)
        response = await self._http.get(
            USERINFO_URL,
            headers={"Authorization": "Bearer " + token.access_token.get_secret_value()},
        )
        if response.status_code != 200:
            return SignInOutcome("failed", attempt)
        identity = _Identity.model_validate_json(response.content)
        connection_id = google_connection_id(identity.sub)
        self._vault.put(str(connection_id), token.refresh_token.get_secret_value())
        await upsert_connection(
            self._store,
            provider="google",
            subject=str(connection_id),  # derived from `sub`; the raw claim is not stored
            new_id=connection_id,
            label=pending.request.label,
            kind="unknown",
            email=identity.confirmed_email,
            at=self._clock(),
        )
        return SignInOutcome("connected", attempt, connection_id)

    async def access_token(self, connection_id: UUID) -> str:
        try:
            refresh = self._vault.get(str(connection_id))
        except Exception:
            raise ProviderError from None
        if refresh is None:
            raise ReconnectRequiredError
        token = await self._exchange({"grant_type": "refresh_token", "refresh_token": refresh})
        return token.access_token.get_secret_value()

    async def disconnect(self, connection_id: UUID) -> None:
        """Forget the refresh token (and ask Google to revoke it, best effort), then mark the
        connection disconnected. Other connections are untouched."""
        refresh = self._vault.get(str(connection_id))
        if refresh is not None:
            # Revocation is a courtesy; forgetting the token is what matters.
            with contextlib.suppress(httpx.HTTPError):
                await self._http.post(REVOKE_URL, data={"token": refresh})
            self._vault.remove(str(connection_id))
        await self._store.disconnect(connection_id, at=self._clock())
