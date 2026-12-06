"""Microsoft sign-in (Outlook.com and Microsoft 365) and access tokens for Graph.

One Entra app registration, a public client (no client secret), the authorization-code flow with
PKCE: `start` returns Microsoft's sign-in address, `complete` takes the loopback redirect. One MSAL
token cache serves every Microsoft connection; each connection is MSAL's home account id
("<object id>.<tenant id>"), so accounts never share a token. `prompt=select_account` always shows
the account picker, so a second account can be added; a confirmed email is offered as
`login_hint` on reconnect. This module is the only place that imports `msal`.

It never logs, returns or stores an access or refresh token, a code, a state, a PKCE verifier or an
MSAL result dictionary.
"""

import asyncio
import base64
import binascii
import json
import re
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Protocol, cast
from uuid import UUID, uuid4

from msal import PublicClientApplication, SerializableTokenCache  # pyright: ignore[reportMissingTypeStubs]
from msal_extensions import PersistedTokenCache  # pyright: ignore[reportMissingTypeStubs]
from msal_extensions.persistence import BasePersistence  # pyright: ignore[reportMissingTypeStubs]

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
from packages.calendar.auth.tokens import TokenCacheStatus, open_persistence, platform_persistence
from packages.calendar.models import normalize_email
from packages.calendar.provider import ConsentRequiredError, ProviderError, ReconnectRequiredError
from packages.calendar.store import CalendarStore
from packages.core.settings import OUTLOOK_CALLBACK_PATH, Settings

SCOPES: tuple[str, ...] = ("Calendars.ReadBasic",)  # MSAL adds openid, profile, offline_access
# Only when the owner names shared mailboxes: there is no ReadBasic variant for shared calendars.
SHARED_SCOPE = "Calendars.Read.Shared"
PERSONAL_TENANT_ID = "9188040d-6c67-4c5b-b112-36a304b66dad"
# Codes Microsoft documents for "this tenant does not let you consent to this app".
CONSENT_CODES = frozenset({65001, 90094, 90093, 900941, 650056})
# An expired or revoked refresh token or session: the owner has to sign in again.
EXPIRED_CODES = frozenset({70008, 700082, 50173})
EXPIRED_ERRORS = frozenset({"invalid_grant", "interaction_required", "login_required"})
CACHE_FILE = "token_cache.bin"
_AADSTS = re.compile(r"AADSTS(\d{5,6})")


def scopes_for(settings: Settings) -> tuple[str, ...]:
    return (*SCOPES, SHARED_SCOPE) if settings.outlook_shared_mailbox_list else SCOPES


class MsalClient(Protocol):
    """The five methods of `msal.PublicClientApplication` used here (all synchronous)."""

    def initiate_auth_code_flow(
        self,
        scopes: list[str],
        redirect_uri: str | None = None,
        state: str | None = None,
        prompt: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]: ...

    def acquire_token_by_auth_code_flow(
        self,
        auth_code_flow: dict[str, Any],
        auth_response: dict[str, Any],
        scopes: list[str] | None = None,
    ) -> dict[str, Any]: ...

    def get_accounts(self, username: str | None = None) -> list[dict[str, Any]]: ...

    def acquire_token_silent_with_error(
        self, scopes: list[str], account: dict[str, Any] | None = None, **kwargs: Any
    ) -> dict[str, Any] | None: ...

    def remove_account(self, account: dict[str, Any]) -> None: ...


class MsalTokenCache:
    """MSAL's cache for every Microsoft connection, with an honest statement of how it is kept."""

    def __init__(self, msal_cache: SerializableTokenCache, status: TokenCacheStatus) -> None:
        self.msal_cache = msal_cache
        self.status = status

    @classmethod
    def in_memory(cls) -> "MsalTokenCache":
        return cls(SerializableTokenCache(), TokenCacheStatus(False, "memory_only"))

    @classmethod
    def build(
        cls,
        directory: Path,
        *,
        persistence_factory: Callable[[str], BasePersistence] = platform_persistence,
    ) -> "MsalTokenCache":
        persistence = open_persistence(directory, CACHE_FILE, persistence_factory)
        if persistence is None:
            return cls(SerializableTokenCache(), TokenCacheStatus(False, "encryption_unavailable"))
        cache = cast("SerializableTokenCache", PersistedTokenCache(persistence))
        return cls(cache, TokenCacheStatus(True, "encrypted"))


def build_msal_client(
    *,
    client_id: str,
    authority: str,
    cache: MsalTokenCache,
    http_client: Any = None,
    instance_discovery: bool | None = None,
) -> MsalClient:
    """The one real MSAL object. `http_client` and `instance_discovery` exist for tests."""
    app = PublicClientApplication(
        client_id,
        authority=authority,
        token_cache=cache.msal_cache,
        http_client=http_client,
        instance_discovery=instance_discovery,
    )
    return cast("MsalClient", app)


class LazyMsalClient:
    """Builds the real client on first use: building it calls Microsoft, so startup never waits
    on the network. Calls already run on a worker thread. A failed build is retried next time."""

    def __init__(self, factory: Callable[[], MsalClient]) -> None:
        self._factory = factory
        self._client: MsalClient | None = None
        self._lock = threading.Lock()

    def _real(self) -> MsalClient:
        with self._lock:
            if self._client is None:
                self._client = self._factory()
            return self._client

    def initiate_auth_code_flow(
        self,
        scopes: list[str],
        redirect_uri: str | None = None,
        state: str | None = None,
        prompt: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        return self._real().initiate_auth_code_flow(
            scopes, redirect_uri=redirect_uri, state=state, prompt=prompt, **kwargs
        )

    def acquire_token_by_auth_code_flow(
        self,
        auth_code_flow: dict[str, Any],
        auth_response: dict[str, Any],
        scopes: list[str] | None = None,
    ) -> dict[str, Any]:
        return self._real().acquire_token_by_auth_code_flow(
            auth_code_flow, auth_response, scopes=scopes
        )

    def get_accounts(self, username: str | None = None) -> list[dict[str, Any]]:
        return self._real().get_accounts(username)

    def acquire_token_silent_with_error(
        self, scopes: list[str], account: dict[str, Any] | None = None, **kwargs: Any
    ) -> dict[str, Any] | None:
        return self._real().acquire_token_silent_with_error(scopes, account=account, **kwargs)

    def remove_account(self, account: dict[str, Any]) -> None:
        self._real().remove_account(account)


def _codes(result: Mapping[str, Any]) -> set[int]:
    """Microsoft's numeric error codes from a result or redirect, never its free text."""
    found: set[int] = set()
    raw = result.get("error_codes")
    if isinstance(raw, list):
        for item in cast("list[Any]", raw):
            try:
                found.add(int(item))
            except (TypeError, ValueError):
                continue
    description = result.get("error_description")
    if isinstance(description, str):
        found.update(int(code) for code in _AADSTS.findall(description))
    return found


def _classify(result: Mapping[str, Any]) -> Literal["consent_required", "abandoned", "failed"]:
    error = result.get("error")
    if error == "consent_required" or _codes(result) & CONSENT_CODES:
        return "consent_required"
    return "abandoned" if error == "access_denied" else "failed"


def _home_account_id(result: Mapping[str, Any]) -> str | None:
    """MSAL's `home_account_id` ("uid.utid"): from client_info, else the ID token's oid and tid."""
    info = result.get("client_info")
    if isinstance(info, str):
        try:
            decoded = json.loads(base64.urlsafe_b64decode(info + "=" * (-len(info) % 4)))
            uid, utid = decoded.get("uid"), decoded.get("utid")
            if isinstance(uid, str) and isinstance(utid, str) and uid and utid:
                return f"{uid}.{utid}"
        except (binascii.Error, ValueError, AttributeError):
            pass
    claims = _claims(result)
    oid, tid = claims.get("oid"), claims.get("tid")
    if isinstance(oid, str) and isinstance(tid, str) and oid and tid:
        return f"{oid}.{tid}"
    return None


def _claims(result: Mapping[str, Any]) -> dict[str, Any]:
    claims = result.get("id_token_claims")
    return cast("dict[str, Any]", claims) if isinstance(claims, dict) else {}


def confirmed_email(claims: Mapping[str, Any]) -> str | None:
    """The signed-in address from the ID token (`email`, else `preferred_username`), if plausible.
    Display and hints only: the connection is identified by its home account id."""
    for name in ("email", "preferred_username"):
        value = claims.get(name)
        if isinstance(value, str) and (email := normalize_email(value)):
            return email
    return None


class MicrosoftSignIn:
    provider = "outlook"

    def __init__(
        self,
        *,
        client: MsalClient,
        store: CalendarStore,
        pending: PendingSignIns,
        attempts: SignInAttempts,
        redirect_uri: str,
        clock: Callable[[], datetime],
        scopes: tuple[str, ...] = SCOPES,
    ) -> None:
        self._client = client
        self._store = store
        self._pending = pending
        self._attempts = attempts
        self._redirect_uri = redirect_uri
        self._clock = clock
        self._scopes = scopes

    async def start(self, request: SignInRequest) -> SignInStart:
        """Begin adding (or reconnecting) an account: Microsoft's address to open in a browser."""
        hint = {"login_hint": request.hint} if request.hint else {}
        try:
            flow = await asyncio.to_thread(
                self._client.initiate_auth_code_flow,
                list(self._scopes),
                redirect_uri=self._redirect_uri,
                prompt="select_account",
                **hint,
            )
            state, url = flow["state"], flow["auth_uri"]
            if not isinstance(state, str) or not isinstance(url, str):
                raise TypeError
        except Exception:
            raise RuntimeError("sign-in could not start") from None
        attempt_id = uuid4()
        self._pending.add(state, PendingSignIn(flow, request, attempt_id, self._clock()))
        self._attempts.begin(attempt_id, provider="outlook", label=request.label)
        return SignInStart(url, attempt_id, int(SIGN_IN_TTL.total_seconds()))

    async def complete(self, params: Mapping[str, str]) -> SignInOutcome:
        """Finish from the redirect's query. Never raises. A missing, unknown, replayed or expired
        state is `rejected` and touches nothing."""
        state = params.get("state")
        if not isinstance(state, str) or STATE.fullmatch(state) is None:
            return SignInOutcome("rejected")
        pending = self._pending.claim(state)
        if pending is None:
            return SignInOutcome("rejected")
        try:
            outcome = await self._finish(pending, params)
        except Exception:  # an unreadable store, a leaky MSAL exception: not even the type is kept
            outcome = SignInOutcome("failed", pending.attempt_id)
        status = "failed" if outcome.status == "rejected" else outcome.status
        self._attempts.finish(pending.attempt_id, status, outcome.connection_id)
        return outcome

    async def _finish(self, pending: PendingSignIn, params: Mapping[str, str]) -> SignInOutcome:
        attempt = pending.attempt_id
        if "error" in params:  # classified without calling MSAL
            return SignInOutcome(_classify(params), attempt)
        try:
            result = await asyncio.to_thread(
                self._client.acquire_token_by_auth_code_flow, pending.secret, dict(params)
            )
        except ValueError:  # MSAL refused the state or the response
            return SignInOutcome("failed", attempt)
        if "error" in result:
            return SignInOutcome(_classify(result), attempt)
        home = _home_account_id(result)
        if home is None:
            return SignInOutcome("failed", attempt)
        claims = _claims(result)
        kind = "personal" if claims.get("tid") == PERSONAL_TENANT_ID else pending.request.kind
        connection_id = await upsert_connection(
            self._store,
            provider="outlook",
            subject=home,
            new_id=uuid4(),
            label=pending.request.label,
            kind=kind,
            email=confirmed_email(claims),
            at=self._clock(),
        )
        return SignInOutcome("connected", attempt, connection_id)

    async def disconnect(self, connection_id: UUID) -> None:
        """Forget this connection's tokens, then mark it disconnected. Others are untouched.
        Local only: the grant is not revoked at Microsoft."""
        home = await self._store.subject_of(connection_id)
        if home is not None:
            try:
                await asyncio.to_thread(self._remove, home)
            except Exception:
                raise RuntimeError("sign-out failed") from None
        await self._store.disconnect(connection_id, at=self._clock())

    def _remove(self, home_account_id: str) -> None:
        for account in self._client.get_accounts():
            if account.get("home_account_id") == home_account_id:
                self._client.remove_account(account)


_NO_ACCOUNT = object()


class MsalTokenSource:
    """A current Graph access token for one connection, asked of MSAL silently (cache, refresh)."""

    def __init__(
        self, client: MsalClient, store: CalendarStore, scopes: tuple[str, ...] = SCOPES
    ) -> None:
        self._client = client
        self._store = store
        self._scopes = scopes
        self._lock = asyncio.Lock()  # MSAL and its cache are synchronous: one call at a time

    async def access_token(self, connection_id: UUID) -> str:
        try:
            home = await self._store.subject_of(connection_id)
        except Exception:
            raise ProviderError from None
        if home is None:
            raise ReconnectRequiredError
        async with self._lock:
            try:
                result = await asyncio.to_thread(self._silent, home)
            except Exception:
                raise ProviderError from None
        return self._token_or_raise(result)

    def _silent(self, home_account_id: str) -> object:
        for account in self._client.get_accounts():
            if account.get("home_account_id") == home_account_id:
                return self._client.acquire_token_silent_with_error(
                    list(self._scopes), account=account
                )
        return _NO_ACCOUNT

    @staticmethod
    def _token_or_raise(result: object) -> str:
        if result is None or result is _NO_ACCOUNT:
            raise ReconnectRequiredError  # nothing cached, or the cache forgot this account
        if not isinstance(result, dict):
            raise ProviderError
        data = cast("dict[str, Any]", result)
        error, token = data.get("error"), data.get("access_token")
        if error is None and isinstance(token, str) and token:
            return token
        codes = _codes(data)
        if error == "consent_required" or codes & CONSENT_CODES:
            raise ConsentRequiredError
        if error in EXPIRED_ERRORS or codes & EXPIRED_CODES:
            raise ReconnectRequiredError
        raise ProviderError


@dataclass(frozen=True)
class MicrosoftSetup:
    configured: bool
    steps: tuple[str, ...]


def microsoft_setup(settings: Settings, saved_client_id: str | None = None) -> MicrosoftSetup:
    """Plain setup steps until Microsoft sign-in is configured; never sample data. An application
    id the owner saved in Integrations counts as much as one in `.env`."""
    steps: list[str] = []
    if settings.outlook_client_id_checked is None and saved_client_id is None:
        steps.append(
            "In the Microsoft Entra admin center register an app for accounts in any "
            "organizational directory and personal Microsoft accounts, platform 'Mobile and "
            f"desktop applications', redirect URI http://127.0.0.1:8765{OUTLOOK_CALLBACK_PATH}, "
            "and the delegated permission Calendars.ReadBasic (see docs/calendar-setup.md)."
        )
        steps.append(
            "Paste the Application (client) ID into Integrations, or put it in .env as "
            "OUTLOOK_CLIENT_ID and restart SIVART."
        )
    if settings.outlook_redirect_uri_checked is None:
        steps.append(
            f"OUTLOOK_REDIRECT_URI must be http://127.0.0.1:<port>{OUTLOOK_CALLBACK_PATH}."
        )
    if settings.outlook_authority_checked is None:
        steps.append(
            "OUTLOOK_AUTHORITY must be https://login.microsoftonline.com/ followed by common, "
            "organizations, consumers or a tenant id."
        )
    return MicrosoftSetup(not steps, tuple(steps))
