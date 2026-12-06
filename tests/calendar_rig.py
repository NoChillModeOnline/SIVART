"""Shared fakes for calendar tests: a clock, a stand-in for MSAL, connection builders and a rig.

Nothing here touches the network. `FakeMsal` has the five methods of
`msal.PublicClientApplication` that the code uses.
"""

import asyncio
import base64
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4, uuid5

from msal_extensions.persistence import BasePersistence  # pyright: ignore[reportMissingTypeStubs]

from packages.calendar.auth.microsoft import MicrosoftSignIn, MsalTokenSource
from packages.calendar.auth.signins import PendingSignIns, SignInAttempts, SignInRequest
from packages.calendar.fetch import (
    CALENDAR_FETCH_MONTH,
    FetchMonthHandler,
    FetchReport,
    request_fetch,
)
from packages.calendar.memory import InMemoryCalendarStore
from packages.calendar.models import (
    CalendarEvent,
    CalendarSource,
    Connection,
    ConnectionStatus,
    Provider,
)
from packages.calendar.provider import CalendarProvider
from packages.calendar.untrusted import UntrustedText
from packages.core.settings import OUTLOOK_CALLBACK_PATH
from packages.policy.engine import PolicyEngine
from packages.policy.executor import Executor
from packages.policy.gate import ActionGate
from packages.policy.memory import InMemoryApprovalStore, InMemoryAuditLog
from packages.policy.seal import ActionSealer
from packages.tools.registry import ToolRegistry

NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
CLIENT_ID = "0f1e2d3c-4b5a-4968-8776-655443322110"
REDIRECT = f"http://127.0.0.1:8765{OUTLOOK_CALLBACK_PATH}"
WORK_TENANT = "5d1c1f3e-0000-4000-8000-00000000a001"
SCHOOL_TENANT = "5d1c1f3e-0000-4000-8000-00000000b002"


class Clock:
    def __init__(self, now: datetime = NOW) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def b64(data: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")


def granted(uid: str, tenant: str = WORK_TENANT, email: str | None = None) -> dict[str, Any]:
    """What the next code exchange in FakeMsal returns for this user."""
    return {"uid": uid, "utid": tenant, "email": email}


class FakeMsal:
    """Stands in for msal.PublicClientApplication: same five methods, no network."""

    def __init__(self) -> None:
        self.cache: dict[str, dict[str, Any]] = {}  # home_account_id -> account dict
        self.exchange: dict[str, Any] = {}  # what the next code exchange returns
        self.raw_exchange: dict[str, Any] | None = None  # returned exactly as given, if set
        self.silent: dict[str, dict[str, Any] | None] = {}  # per home id; missing = a good token
        self.initiated: list[dict[str, Any]] = []
        self.exchanged = 0
        self.raise_on: set[str] = set()

    def _boom(self, name: str) -> None:
        if name in self.raise_on:
            raise RuntimeError(
                "Bearer sk-live-leaky-secret in upstream text"
            )  # pragma: allowlist secret

    def initiate_auth_code_flow(
        self,
        scopes: list[str],
        redirect_uri: str | None = None,
        state: str | None = None,
        prompt: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        self._boom("initiate_auth_code_flow")
        issued = f"state-{len(self.initiated)}-{uuid4().hex}"
        flow = {
            "state": issued,
            "code_verifier": f"verifier-{issued}",
            "auth_uri": f"https://login.microsoftonline.com/common/oauth2/v2.0/authorize?state={issued}",
            "redirect_uri": redirect_uri,
            "scope": scopes,
            "prompt": prompt,
            **kwargs,  # login_hint, recorded so a test can see what was sent
        }
        self.initiated.append(flow)
        return flow

    def acquire_token_by_auth_code_flow(
        self,
        auth_code_flow: dict[str, Any],
        auth_response: dict[str, Any],
        scopes: list[str] | None = None,
    ) -> dict[str, Any]:
        self._boom("acquire_token_by_auth_code_flow")
        self.exchanged += 1
        if auth_response.get("state") != auth_code_flow["state"]:
            raise ValueError("state mismatch")
        if self.raw_exchange is not None:
            return self.raw_exchange
        granted_user = dict(self.exchange)
        if "error" in granted_user:
            return granted_user
        uid, utid = granted_user["uid"], granted_user["utid"]
        home = f"{uid}.{utid}"
        self.cache[home] = {"home_account_id": home, "username": f"{uid}@example.test"}
        claims: dict[str, Any] = {"tid": utid, "oid": uid}
        if granted_user.get("email"):
            claims["preferred_username"] = granted_user["email"]
        return {
            "access_token": f"at-for-{home}",  # pragma: allowlist secret
            "id_token_claims": claims,
            "client_info": b64({"uid": uid, "utid": utid}),
        }

    def get_accounts(self, username: str | None = None) -> list[dict[str, Any]]:
        self._boom("get_accounts")
        return list(self.cache.values())

    def acquire_token_silent_with_error(
        self, scopes: list[str], account: dict[str, Any] | None = None, **kwargs: Any
    ) -> dict[str, Any] | None:
        self._boom("acquire_token_silent_with_error")
        if account is None:
            return None
        home = account["home_account_id"]
        if home in self.silent:
            return self.silent[home]
        return {"access_token": f"at-for-{home}", "expires_in": 3600}  # pragma: allowlist secret

    def remove_account(self, account: dict[str, Any]) -> None:
        self._boom("remove_account")
        self.cache.pop(account["home_account_id"], None)


def connection(
    provider: Provider = "demo",
    *,
    label: str = "Demo",
    status: ConnectionStatus = ConnectionStatus.CONNECTED,
    email: str | None = None,
    connection_id: UUID | None = None,
) -> Connection:
    return Connection(
        id=connection_id or uuid4(),
        provider=provider,
        label=label,
        kind="work" if provider == "outlook" else "unknown",
        email=email,
        status=status,
        created_at=NOW,
        updated_at=NOW,
    )


async def add_connection(
    store: InMemoryCalendarStore, provider: Provider = "demo", **kwargs: Any
) -> Connection:
    made = connection(provider, **kwargs)
    await store.add_connection(made, subject=str(made.id))
    return made


class Rig:
    """A Microsoft sign-in wired to fakes: a clock, MSAL, an in-memory store."""

    def __init__(self, store: InMemoryCalendarStore | None = None) -> None:
        self.clock = Clock()
        self.msal = FakeMsal()
        self.store = store or InMemoryCalendarStore()
        self.pending = PendingSignIns(self.clock)
        self.attempts = SignInAttempts(self.clock)
        self.signin = MicrosoftSignIn(
            client=self.msal,
            store=self.store,
            pending=self.pending,
            attempts=self.attempts,
            redirect_uri=REDIRECT,
            clock=self.clock,
        )
        self.tokens = MsalTokenSource(self.msal, self.store)

    async def start(self, label: str = "Work", **kwargs: Any) -> str:
        """Start a sign-in and return the state Microsoft would send back."""
        await self.signin.start(SignInRequest(label=label, **kwargs))
        return str(self.msal.initiated[-1]["state"])

    async def sign_in(
        self, uid: str, tenant: str = WORK_TENANT, label: str = "Work", email: str | None = None
    ) -> UUID:
        self.msal.exchange = granted(uid, tenant, email)
        state = await self.start(label)
        outcome = await self.signin.complete({"code": "authcode-1", "state": state})
        assert outcome.status == "connected", outcome
        assert outcome.connection_id is not None
        return outcome.connection_id


# --- the gate, executor and a scriptable provider -------------------------------------------------

OWNER = "owner"
_SCRIPT_NAMESPACE = UUID("0a1b2c3d-0000-4000-8000-00000000c0de")


class Scripted:
    """A provider whose calendars and events a test sets by hand. Counts what it is asked."""

    def __init__(self, calendars: dict[str, bool] | None = None) -> None:
        self.listing = calendars if calendars is not None else {"primary": True}
        self.by_calendar: dict[str, list[CalendarEvent]] = {}
        self.list_error: Exception | None = None
        self.event_errors: dict[str, Exception] = {}
        self.calendar_calls = 0
        self.event_calls: list[tuple[str, datetime, datetime]] = []
        self.hold: asyncio.Event | None = None  # set: listing waits until the event is set

    @property
    def is_demo(self) -> bool:
        return False

    @staticmethod
    def calendar_id(connection_id: UUID, name: str) -> UUID:
        return uuid5(_SCRIPT_NAMESPACE, f"{connection_id}:{name}")

    async def calendars(self, connection_id: UUID) -> list[CalendarSource]:
        self.calendar_calls += 1
        if self.hold is not None:
            await self.hold.wait()
        if self.list_error is not None:
            raise self.list_error
        return [
            CalendarSource(
                id=self.calendar_id(connection_id, name),
                connection_id=connection_id,
                provider_calendar_id=name,
                name=UntrustedText(name.title()),
                is_default=name == "primary",
                enabled=enabled,
            )
            for name, enabled in self.listing.items()
        ]

    async def events(
        self, connection_id: UUID, calendar: CalendarSource, start: datetime, end: datetime
    ) -> list[CalendarEvent]:
        self.event_calls.append((calendar.provider_calendar_id, start, end))
        error = self.event_errors.get(calendar.provider_calendar_id)
        if error is not None:
            raise error
        return [
            e.model_copy(update={"connection_id": connection_id, "calendar_id": calendar.id})
            for e in self.by_calendar.get(calendar.provider_calendar_id, [])
        ]


def timed(
    event_id: str, starts: datetime, *, hours: float = 1, title: str = "Meeting", **extra: Any
) -> CalendarEvent:
    """An event to put in a Scripted calendar; its connection and calendar are filled in there."""
    return CalendarEvent(
        connection_id=uuid4(),
        calendar_id=uuid4(),
        provider_event_id=event_id,
        title=UntrustedText(title),
        starts_at=starts,
        ends_at=starts + timedelta(hours=hours),
        time_zone="UTC",
        **extra,
    )


@dataclass
class Gated:
    store: InMemoryCalendarStore
    audit: InMemoryAuditLog
    gate: ActionGate
    executor: Executor
    providers: dict[UUID, CalendarProvider]


def gated(
    store: InMemoryCalendarStore | None = None,
    *,
    clock: Callable[[], datetime] = lambda: NOW,
    allowlisted: bool = True,
) -> Gated:
    """The real gate and executor around `calendar.fetch_month`, all in memory. A connection is
    served by whichever provider the test registers for it in `providers`."""
    store = store or InMemoryCalendarStore()
    providers: dict[UUID, CalendarProvider] = {}
    sealer, audit = ActionSealer(), InMemoryAuditLog()
    gate = ActionGate(
        engine=PolicyEngine(
            ToolRegistry([CALENDAR_FETCH_MONTH]),
            external_read_allowlist=[CALENDAR_FETCH_MONTH.name] if allowlisted else [],
        ),
        approvals=InMemoryApprovalStore(),
        audit=audit,
        owner_id=OWNER,
        sealer=sealer,
    )
    handler = FetchMonthHandler(store, lambda c: providers.get(c.id), clock=clock)
    executor = Executor(
        handlers={CALENDAR_FETCH_MONTH.name: handler}, sealer=sealer, audit=audit, clock=clock
    )
    return Gated(store, audit, gate, executor, providers)


async def fetch(
    rig: Gated, connection_id: UUID, month: str = "2026-11", key: str | None = None
) -> FetchReport:
    return await request_fetch(
        gate=rig.gate,
        executor=rig.executor,
        owner_id=OWNER,
        connection_id=connection_id,
        month=month,
        idempotency_key=key or uuid4().hex,
    )


class MemoryPersistence(BasePersistence):  # pyright: ignore[reportUntypedBaseClass]
    """A stand-in for the platform's encrypted file: it holds what was saved, in memory."""

    def __init__(self, location: str | None = None) -> None:
        self.content: str | None = None
        self._location = location

    def save(self, content: str) -> None:
        self.content = content
        if self._location is not None:  # like the real store, saving leaves a file behind
            Path(self._location).write_text("stand-in", encoding="utf-8")

    def load(self) -> str:
        if self.content is None:
            raise FileNotFoundError
        return self.content

    def time_last_modified(self) -> float:
        return 0.0

    def touch(self) -> None:
        return None

    def get_location(self) -> str:
        return "memory"


class Files:
    """One in-memory file per location: a second runtime (a restart) finds what the first saved."""

    def __init__(self) -> None:
        self.by_location: dict[str, MemoryPersistence] = {}

    def __call__(self, location: str) -> BasePersistence:
        return self.by_location.setdefault(location, MemoryPersistence(location))
