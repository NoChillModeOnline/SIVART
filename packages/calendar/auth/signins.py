"""What both providers' sign-ins share: requests, pending states, attempts, connection upsert.

A sign-in is started by the owner (optionally with an email as a hint, or to reconnect an existing
connection) and finished by the provider's redirect to the loopback callback. A state can be claimed
once, within ten minutes, and only by the process that issued it. The connection is identified by
the provider's stable account id: signing in again to the same account revives that connection and
refreshes its email; a different account becomes a new connection.

Nothing here logs or returns a token, code, state or verifier; outcomes are codes.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from packages.calendar.models import (
    MAX_EMAIL_LENGTH,
    MAX_LABEL_LENGTH,
    AccountKind,
    Connection,
    ConnectionStatus,
    Provider,
    normalize_email,
)
from packages.calendar.store import CalendarStore, DuplicateConnectionError

SIGN_IN_TTL = timedelta(minutes=10)
MAX_PENDING_SIGN_INS = 8
MAX_ATTEMPTS = 20
STATE = re.compile(r"[A-Za-z0-9._~-]{1,128}")

SignInKind = Literal["work", "school"]
AttemptStatus = Literal["pending", "connected", "consent_required", "abandoned", "failed"]
OutcomeStatus = Literal["connected", "consent_required", "abandoned", "failed", "rejected"]


class SignInRequest(BaseModel):
    """What the owner sends to start a sign-in."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    label: str = Field(min_length=1, max_length=MAX_LABEL_LENGTH)
    kind: SignInKind = "work"  # Microsoft only; a personal account is detected from its tenant
    login_hint: str | None = Field(default=None, max_length=MAX_EMAIL_LENGTH)

    @field_validator("label")
    @classmethod
    def _printable(cls, value: str) -> str:
        label = value.strip()
        if not label or not label.isprintable():
            raise ValueError("label must be printable text")
        return label

    @property
    def hint(self) -> str | None:
        """The hint if it is a plausible address; anything else is dropped, never sent."""
        return normalize_email(self.login_hint)


@dataclass(frozen=True)
class SignInStart:
    authorization_url: str = field(repr=False)  # carries the state: not for logs
    attempt_id: UUID
    expires_in_seconds: int


@dataclass(frozen=True)
class SignInOutcome:
    status: OutcomeStatus
    attempt_id: UUID | None = None
    connection_id: UUID | None = None


@dataclass(frozen=True)
class PendingSignIn:
    # Provider state for the code exchange (MSAL's flow, or Google's PKCE verifier): never logged.
    secret: Any = field(repr=False)
    request: SignInRequest
    attempt_id: UUID
    issued_at: datetime


class PendingSignIns:
    """Sign-ins started and not yet redirected back. Small; drops its oldest entry when full."""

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
            del self._entries[next(iter(self._entries))]
        self._entries[state] = pending

    def claim(self, state: str) -> PendingSignIn | None:
        """Remove and return the sign-in for this state, or None if unknown, used or expired.
        There is no await here, so two callbacks with one state cannot both win."""
        self._prune()
        return self._entries.pop(state, None)

    def __len__(self) -> int:
        self._prune()
        return len(self._entries)


@dataclass(frozen=True)
class SignInAttempt:
    """How one sign-in ended, for the GUI. No tokens, codes or provider text."""

    attempt_id: UUID
    provider: Provider
    label: str
    status: AttemptStatus
    connection_id: UUID | None
    started_at: datetime


class SignInAttempts:
    """A short history, because a consent block at the first sign-in leaves no connection row."""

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

    def begin(self, attempt_id: UUID, *, provider: Provider, label: str) -> None:
        self._attempts[attempt_id] = SignInAttempt(
            attempt_id, provider, label, "pending", None, self._clock()
        )
        while len(self._attempts) > self._max:
            del self._attempts[next(iter(self._attempts))]

    def finish(
        self, attempt_id: UUID, status: AttemptStatus, connection_id: UUID | None = None
    ) -> None:
        attempt = self._attempts.get(attempt_id)
        if attempt is not None:
            self._attempts[attempt_id] = replace(
                attempt, status=status, connection_id=connection_id
            )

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


async def upsert_connection(
    store: CalendarStore,
    *,
    provider: Provider,
    subject: str,
    new_id: UUID,
    label: str,
    kind: AccountKind,
    email: str | None,
    at: datetime,
) -> UUID:
    """The connection for this provider account: revived (status and email) if known, else added.

    The owner's first label and kind stay on a known connection. A lost race to add the same
    account is treated as a revive of the winner's row."""
    existing = await store.connection_for_subject(provider, subject)
    if existing is None:
        try:
            await store.add_connection(
                Connection(
                    id=new_id,
                    provider=provider,
                    label=label,
                    kind=kind,
                    email=email,
                    status=ConnectionStatus.CONNECTED,
                    created_at=at,
                    updated_at=at,
                ),
                subject=subject,
            )
            return new_id
        except DuplicateConnectionError:
            existing = await store.connection_for_subject(provider, subject)
            if existing is None:
                raise
    await store.update_connection(
        existing.id, at=at, status=ConnectionStatus.CONNECTED, email=email
    )
    return existing.id
