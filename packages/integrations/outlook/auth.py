"""Outlook sign-in and tokens (ADR 0006, Phase 2 slice 6).

One app registration (a public client: no client secret), the authorization-code flow with PKCE in
two steps (`start` returns Microsoft's sign-in address, `complete` takes the redirect back), and one
MSAL token cache shared by every account. This module is the only place that imports `msal`.

What it never does: log, return or store an access token, a refresh token, an authorization code, a
state, a PKCE verifier or an MSAL result dictionary. Failures are reason codes and exception types.
A token cache is persisted only through the platform's own encryption (Windows DPAPI, macOS
Keychain); where none exists it stays in memory, so a restart means signing in again.
"""

import asyncio
import base64
import binascii
import contextlib
import json
import os
import re
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any, Literal, Protocol, cast
from uuid import UUID, uuid4

import msal_extensions  # pyright: ignore[reportMissingTypeStubs]
from msal import PublicClientApplication, SerializableTokenCache  # pyright: ignore[reportMissingTypeStubs]
from msal_extensions import PersistedTokenCache  # pyright: ignore[reportMissingTypeStubs]
from msal_extensions.persistence import BasePersistence  # pyright: ignore[reportMissingTypeStubs]
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from packages.core.settings import OUTLOOK_CALLBACK_PATH, Settings
from packages.integrations.outlook.models import (
    MAX_LABEL_LENGTH,
    AccountStatus,
    CalendarAccount,
)
from packages.integrations.outlook.provider import (
    CalendarProviderError,
    ConsentRequiredError,
    SignInExpiredError,
)
from packages.integrations.outlook.store import CalendarStore

SCOPES: tuple[str, ...] = ("Calendars.ReadBasic",)  # MSAL adds openid, profile and offline_access
# Only for shared mailboxes, and only when the owner names some. There is no ReadBasic variant, so
# this is a wider grant than SCOPES; the Graph $select in graph.py is what keeps bodies out.
SHARED_SCOPE = "Calendars.Read.Shared"


def scopes_for(settings: Settings) -> tuple[str, ...]:
    """The default scope, plus the shared one only when shared mailboxes are configured."""
    return (*SCOPES, SHARED_SCOPE) if settings.outlook_shared_mailbox_list else SCOPES


PERSONAL_TENANT_ID = (
    "9188040d-6c67-4c5b-b112-36a304b66dad"  # Microsoft's tenant for personal accounts
)
# The error codes Microsoft documents for "this tenant does not let you consent to this app".
CONSENT_CODES = frozenset({65001, 90094, 90093, 900941, 650056})
# An expired or revoked refresh token or session: the owner has to sign in again.
EXPIRED_CODES = frozenset({70008, 700082, 50173})
EXPIRED_ERRORS = frozenset({"invalid_grant", "interaction_required", "login_required"})
SIGN_IN_TTL = timedelta(minutes=10)
MAX_PENDING_SIGN_INS = 8
MAX_ATTEMPTS = 20
CACHE_FILE = "token_cache.bin"
_STATE = re.compile(r"[A-Za-z0-9._~-]{1,128}")  # MSAL's states are URL-safe; anything else is junk
_AADSTS = re.compile(r"AADSTS(\d{5,6})")

SignInKind = Literal["work", "school"]
AttemptStatus = Literal["pending", "connected", "consent_required", "abandoned", "failed"]
OutcomeStatus = Literal["connected", "consent_required", "abandoned", "failed", "rejected"]
CacheReason = Literal["encrypted", "encryption_unavailable", "memory_only"]


class TokenCacheLocationError(Exception):
    """The token cache folder is somewhere it must not be. The text never carries a path."""

    def __init__(self) -> None:
        super().__init__("token cache location is not allowed")


# --- what MSAL must offer us ----------------------------------------------------------------------


class MsalClient(Protocol):
    """The five methods of `msal.PublicClientApplication` this module uses (synchronous)."""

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


# --- the token cache ------------------------------------------------------------------------------


@dataclass(frozen=True)
class TokenCacheStatus:
    persisted: bool
    reason: CacheReason


def default_cache_dir(platform: str, env: Mapping[str, str], home: Path) -> Path:
    """The per-user folder for the cache on each platform. Derived by hand: no extra dependency."""
    if platform == "win32":
        base = env.get("LOCALAPPDATA")
        return (Path(base) if base else home / "AppData" / "Local") / "sivart"
    if platform == "darwin":
        return home / "Library" / "Application Support" / "sivart"
    xdg = env.get("XDG_STATE_HOME")
    # XDG_STATE_HOME is a POSIX path whichever machine evaluates it: on a Windows host
    # `Path("/home/o/state").is_absolute()` is False (no drive letter), so judge it as POSIX.
    if xdg and PurePosixPath(xdg).is_absolute():
        return Path(xdg) / "sivart"
    return home / ".local" / "state" / "sivart"


def forbidden_roots(settings: Settings) -> tuple[Path, ...]:
    """Folders the token cache must never be inside: the repo, the working directory, and every
    folder the application reads from or writes to."""
    repo = Path(__file__).resolve().parents[3]
    roots = [repo, Path.cwd(), *settings.repo_root_paths, settings.artifact_root, settings.web_dist]
    vault = settings.obsidian_vault_path
    if vault is not None:
        roots.append(vault)
    return tuple(roots)


def resolve_cache_dir(
    configured: str,
    *,
    platform: str,
    env: Mapping[str, str],
    home: Path,
    forbidden: Sequence[Path],
) -> Path:
    """The folder to keep the cache in, or TokenCacheLocationError if it is inside a forbidden root.

    Symlinks and `..` are resolved first, so a path cannot hide a location inside the repo.
    """
    raw = configured.strip()
    candidate = Path(raw) if raw else default_cache_dir(platform, env, home)
    resolved = candidate.resolve()
    for root in forbidden:
        protected = Path(root).resolve()
        if resolved == protected or resolved.is_relative_to(protected):
            raise TokenCacheLocationError
    return resolved


def platform_persistence(location: str) -> BasePersistence:
    """The platform's encrypted store (DPAPI, Keychain, libsecret); raises where there is none."""
    built = msal_extensions.build_encrypted_persistence(location)  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    return cast("BasePersistence", built)


class TokenCache:
    """MSAL's token cache for every account, with an honest statement of how it is kept."""

    def __init__(self, msal_cache: SerializableTokenCache, status: TokenCacheStatus) -> None:
        self.msal_cache = msal_cache
        self.status = status

    @classmethod
    def in_memory(cls) -> "TokenCache":
        return cls(
            SerializableTokenCache(), TokenCacheStatus(persisted=False, reason="memory_only")
        )

    @classmethod
    def build(
        cls,
        directory: Path,
        *,
        persistence_factory: Callable[[str], BasePersistence] = platform_persistence,
    ) -> "TokenCache":
        """A cache persisted through the platform's encryption, or in memory if there is none.

        There is no plaintext fallback. Where encryption is unavailable (for example headless
        Linux) nothing is written, not even the folder, and the status says so.
        """
        existed = directory.exists()
        try:
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            if os.name == "posix":
                directory.chmod(0o700)
            persistence = persistence_factory(str(directory / CACHE_FILE))
        except Exception:
            if not existed:
                with contextlib.suppress(OSError):
                    directory.rmdir()
            unavailable = TokenCacheStatus(persisted=False, reason="encryption_unavailable")
            return cls(SerializableTokenCache(), unavailable)
        cache = cast("SerializableTokenCache", PersistedTokenCache(persistence))
        return cls(cache, TokenCacheStatus(persisted=True, reason="encrypted"))


def build_msal_client(
    *,
    client_id: str,
    authority: str,
    cache: TokenCache,
    http_client: Any = None,
    instance_discovery: bool | None = None,
) -> MsalClient:
    """The one real MSAL object. `http_client` and `instance_discovery` exist so tests can stub
    Microsoft; production passes neither."""
    app = PublicClientApplication(
        client_id,
        authority=authority,
        token_cache=cache.msal_cache,
        http_client=http_client,
        instance_discovery=instance_discovery,
    )
    return cast("MsalClient", app)


class LazyMsalClient:
    """An `MsalClient` that builds the real one on first use.

    `PublicClientApplication.__init__` asks Microsoft for the authority's configuration, so building
    it while the API starts would make startup depend on the network. Every call here already runs
    on a worker thread (`asyncio.to_thread`), so building under a lock blocks nothing important.
    A failed build is not remembered: the next call tries again.
    """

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


# --- sign-ins in flight ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PendingSignIn:
    # MSAL's flow dictionary holds the PKCE verifier: it must never be printed or logged.
    flow: dict[str, Any] = field(repr=False)
    label: str
    kind: SignInKind
    attempt_id: UUID
    issued_at: datetime


class PendingSignIns:
    """Sign-ins the owner started and Microsoft has not yet redirected back for.

    A state can be claimed once, only within the time limit, and only if this process issued it;
    the store is small and drops its oldest entry when full. Single-process, like the rate limiter.
    """

    def __init__(
        self,
        clock: Callable[[], datetime],
        *,
        ttl: timedelta = SIGN_IN_TTL,
        max_pending: int = MAX_PENDING_SIGN_INS,
    ) -> None:
        self._clock = clock
        self._ttl = ttl
        self._max = max_pending
        self._entries: dict[str, PendingSignIn] = {}

    def _prune(self) -> None:
        now = self._clock()
        for state in [s for s, e in self._entries.items() if e.issued_at + self._ttl <= now]:
            del self._entries[state]

    def add(self, state: str, pending: PendingSignIn) -> None:
        self._prune()
        while len(self._entries) >= self._max:
            del self._entries[next(iter(self._entries))]  # the oldest
        self._entries[state] = pending

    def claim(self, state: str) -> PendingSignIn | None:
        """Remove and return the sign-in for this state, or None if unknown, used or expired.

        There is no await here, so two callbacks with one state cannot both win.
        """
        self._prune()
        return self._entries.pop(state, None)

    def __len__(self) -> int:
        self._prune()
        return len(self._entries)


@dataclass(frozen=True)
class SignInAttempt:
    """How one sign-in the owner started ended, for the GUI. No tokens, no codes, no text."""

    attempt_id: UUID
    label: str
    kind: SignInKind
    status: AttemptStatus
    account_id: UUID | None
    started_at: datetime


class SignInAttempts:
    """A short, bounded history of sign-ins, because a consent block at the FIRST sign-in leaves no
    account row to carry a status."""

    def __init__(
        self,
        clock: Callable[[], datetime],
        *,
        ttl: timedelta = SIGN_IN_TTL,
        max_attempts: int = MAX_ATTEMPTS,
    ) -> None:
        self._clock = clock
        self._ttl = ttl
        self._max = max_attempts
        self._attempts: dict[UUID, SignInAttempt] = {}

    def begin(self, attempt_id: UUID, *, label: str, kind: SignInKind) -> None:
        self._attempts[attempt_id] = SignInAttempt(
            attempt_id, label, kind, "pending", None, self._clock()
        )
        while len(self._attempts) > self._max:
            del self._attempts[next(iter(self._attempts))]

    def finish(
        self, attempt_id: UUID, status: AttemptStatus, account_id: UUID | None = None
    ) -> None:
        attempt = self._attempts.get(attempt_id)
        if attempt is not None:
            self._attempts[attempt_id] = replace(attempt, status=status, account_id=account_id)

    def recent(self) -> list[SignInAttempt]:
        """Newest first. A sign-in nobody came back to is shown as abandoned."""
        now = self._clock()
        shown = [
            replace(a, status="abandoned")
            if a.status == "pending" and a.started_at + self._ttl <= now
            else a
            for a in self._attempts.values()
        ]
        return list(reversed(shown))


# --- the sign-in service --------------------------------------------------------------------------


class SignInRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    label: str = Field(min_length=1, max_length=MAX_LABEL_LENGTH)
    kind: SignInKind = "work"

    @field_validator("label")
    @classmethod
    def _printable_and_not_blank(cls, value: str) -> str:
        label = value.strip()
        if not label or not label.isprintable():
            raise ValueError("label must be printable text")
        return label


@dataclass(frozen=True)
class SignInStart:
    authorization_url: str = field(repr=False)  # carries the state: not for logs
    attempt_id: UUID
    expires_in_seconds: int


@dataclass(frozen=True)
class SignInOutcome:
    status: OutcomeStatus
    attempt_id: UUID | None = None
    account_id: UUID | None = None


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


def _classify_error(
    result: Mapping[str, Any],
) -> Literal["consent_required", "abandoned", "failed"]:
    error = result.get("error")
    if error == "consent_required" or _codes(result) & CONSENT_CODES:
        return "consent_required"
    return "abandoned" if error == "access_denied" else "failed"


def _home_account_id(result: Mapping[str, Any]) -> str | None:
    """MSAL's `home_account_id` ("uid.utid"): from client_info, else the id token's oid and tid."""
    info = result.get("client_info")
    if isinstance(info, str):
        try:
            decoded = json.loads(base64.urlsafe_b64decode(info + "=" * (-len(info) % 4)))
            uid, utid = decoded.get("uid"), decoded.get("utid")
            if isinstance(uid, str) and isinstance(utid, str) and uid and utid:
                return f"{uid}.{utid}"
        except (binascii.Error, ValueError, AttributeError):
            pass
    claims = result.get("id_token_claims")
    if isinstance(claims, dict):
        oid, tid = claims.get("oid"), claims.get("tid")  # type: ignore[union-attr]
        if isinstance(oid, str) and isinstance(tid, str) and oid and tid:
            return f"{oid}.{tid}"
    return None


class OutlookSignIn:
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

    async def start(self, label: str, kind: SignInKind = "work") -> SignInStart:
        """Begin adding an account: returns the Microsoft address the owner opens in a browser."""
        try:
            request = SignInRequest(label=label, kind=kind)
        except ValidationError:
            raise ValueError("invalid sign-in request") from None
        try:
            flow = await asyncio.to_thread(
                self._client.initiate_auth_code_flow,
                list(self._scopes),
                redirect_uri=self._redirect_uri,
                prompt="select_account",  # so a second account can be added
            )
            state, url = flow["state"], flow["auth_uri"]
            if not isinstance(state, str) or not isinstance(url, str):
                raise TypeError
        except Exception:
            raise RuntimeError("sign-in could not start") from None
        attempt_id = uuid4()
        self._pending.add(
            state,
            PendingSignIn(
                flow=flow,
                label=request.label,
                kind=request.kind,
                attempt_id=attempt_id,
                issued_at=self._clock(),
            ),
        )
        self._attempts.begin(attempt_id, label=request.label, kind=request.kind)
        return SignInStart(url, attempt_id, int(SIGN_IN_TTL.total_seconds()))

    async def complete(self, params: Mapping[str, str]) -> SignInOutcome:
        """Finish a sign-in from the redirect's query. Never raises; says only how it ended.

        A missing, unknown, replayed, expired or odd state is `rejected` and touches nothing.
        """
        state = params.get("state")
        if not isinstance(state, str) or _STATE.fullmatch(state) is None:
            return SignInOutcome("rejected")
        pending = self._pending.claim(state)
        if pending is None:
            return SignInOutcome("rejected")
        try:
            outcome = await self._finish(pending, params)
        except Exception:  # an unreadable store, a leaky MSAL exception: the type is not even kept
            outcome = SignInOutcome("failed", pending.attempt_id)
        self._attempts.finish(
            pending.attempt_id, cast("AttemptStatus", outcome.status), outcome.account_id
        )
        return outcome

    async def _finish(self, pending: PendingSignIn, params: Mapping[str, str]) -> SignInOutcome:
        attempt = pending.attempt_id
        if "error" in params:  # an error redirect is classified without calling MSAL
            return SignInOutcome(_classify_error(params), attempt)
        try:
            result = await asyncio.to_thread(
                self._client.acquire_token_by_auth_code_flow, pending.flow, dict(params)
            )
        except ValueError:  # MSAL refused the state or the response
            return SignInOutcome("failed", attempt)
        if "error" in result:
            return SignInOutcome(_classify_error(result), attempt)
        home = _home_account_id(result)
        if home is None:
            return SignInOutcome("failed", attempt)
        claims = result.get("id_token_claims")
        tid = cast("dict[str, Any]", claims).get("tid") if isinstance(claims, dict) else None
        kind = "personal" if tid == PERSONAL_TENANT_ID else pending.kind
        account_id = await self._upsert_account(home, pending.label, kind)
        return SignInOutcome("connected", attempt, account_id)

    async def _upsert_account(
        self, home_account_id: str, label: str, kind: Literal["work", "school", "personal"]
    ) -> UUID:
        now = self._clock()
        existing = await self._store.account_for_sign_in("outlook", home_account_id)
        if existing is None:
            account = CalendarAccount(
                id=uuid4(),
                provider="outlook",
                label=label,
                tenant_kind=kind,
                status=AccountStatus.CONNECTED,
            )
            try:
                await self._store.add_account(account, msal_account_id=home_account_id, at=now)
                return account.id
            except Exception:
                # Lost a race to add the same sign-in: treat it as a refresh of the winner's row.
                existing = await self._store.account_for_sign_in("outlook", home_account_id)
                if existing is None:
                    raise
        # The owner's first label and kind stay; only the status comes back to connected.
        await self._store.set_account_status(existing.id, AccountStatus.CONNECTED, at=now)
        return existing.id

    async def sign_out(self, account_id: UUID) -> None:
        """Forget this account's tokens, then mark it disconnected. Other accounts are untouched.

        Local only: Microsoft is not told and the browser session is not ended.
        """
        home = await self._store.msal_account_id(account_id)
        if home is not None:
            try:
                await asyncio.to_thread(self._remove, home)
            except Exception:
                raise RuntimeError("sign-out failed") from None
        await self._store.disconnect_account(account_id, at=self._clock())

    def _remove(self, home_account_id: str) -> None:
        for account in self._client.get_accounts():
            if account.get("home_account_id") == home_account_id:
                self._client.remove_account(account)


# --- tokens for the Graph provider ----------------------------------------------------------------

_NO_ACCOUNT = object()


class MsalTokenSource:
    """Implements `graph.AccessTokenSource`: a current access token for one stored account.

    It asks MSAL silently (cache, then refresh) for the MSAL account that belongs to this stored
    account, so several accounts never share a token.
    """

    def __init__(
        self, client: MsalClient, store: CalendarStore, scopes: tuple[str, ...] = SCOPES
    ) -> None:
        self._client = client
        self._store = store
        self._scopes = scopes
        self._lock = asyncio.Lock()  # MSAL and its cache are synchronous: one call at a time

    async def access_token(self, account_id: UUID) -> str:
        try:
            home = await self._store.msal_account_id(account_id)
        except Exception:
            raise CalendarProviderError from None
        if home is None:
            raise SignInExpiredError
        async with self._lock:
            try:
                result = await asyncio.to_thread(self._silent, home)
            except Exception:
                raise CalendarProviderError from None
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
            raise SignInExpiredError  # nothing cached, or the cache no longer knows this account
        if not isinstance(result, dict):
            raise CalendarProviderError
        data = cast("dict[str, Any]", result)
        error = data.get("error")
        token = data.get("access_token")
        if error is None and isinstance(token, str) and token:
            return token
        codes = _codes(data)
        if error == "consent_required" or codes & CONSENT_CODES:
            raise ConsentRequiredError
        if error in EXPIRED_ERRORS or codes & EXPIRED_CODES:
            raise SignInExpiredError
        raise CalendarProviderError


# --- what the owner sees when sign-in is not set up -----------------------------------------------


@dataclass(frozen=True)
class OutlookSetup:
    state: Literal["disconnected", "configured"]
    configured: bool
    steps: tuple[str, ...]


def outlook_setup(settings: Settings) -> OutlookSetup:
    """`disconnected` with plain setup steps until sign-in is configured; never sample data."""
    steps: list[str] = []
    if settings.outlook_client_id_checked is None:
        steps.append(
            "In the Microsoft Entra admin center register an app: accounts in any organizational "
            "directory and personal Microsoft accounts, platform 'Mobile and desktop "
            f"applications', redirect URI http://127.0.0.1:8765{OUTLOOK_CALLBACK_PATH}, and the "
            "delegated permission Calendars.ReadBasic."
        )
        steps.append("Copy the app's Application (client) ID into .env as OUTLOOK_CLIENT_ID.")
        steps.append("Restart SIVART, then add an account.")
    if settings.outlook_redirect_uri_checked is None:
        steps.append(
            f"OUTLOOK_REDIRECT_URI must be http://127.0.0.1:<port>{OUTLOOK_CALLBACK_PATH}: plain "
            "http to this machine, with a port, and exactly that path."
        )
    if settings.outlook_authority_checked is None:
        steps.append(
            "OUTLOOK_AUTHORITY must be https://login.microsoftonline.com/ followed by common, "
            "organizations, consumers or a tenant id."
        )
    configured = not steps
    return OutlookSetup("configured" if configured else "disconnected", configured, tuple(steps))
