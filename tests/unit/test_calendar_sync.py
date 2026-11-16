"""The calendar.sync tool end to end through the real gate and executor (Phase 2, slice 5b).

Everything runs in memory: the in-memory calendar store, the fake provider, the in-memory approval
store and audit log. No network, no database.
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4, uuid5

import pytest

from packages.integrations.outlook.fake import HOSTILE_SUBJECT, FakeCalendarProvider
from packages.integrations.outlook.memory import InMemoryCalendarStore
from packages.integrations.outlook.models import (
    AccountStatus,
    CalendarAccount,
    CalendarEvent,
    CalendarInfo,
    SyncOutcome,
    SyncResult,
)
from packages.integrations.outlook.provider import (
    CalendarProvider,
    CalendarProviderError,
    ConsentRequiredError,
    RateLimitedError,
    SignInExpiredError,
)
from packages.integrations.outlook.store import AccountUnavailableError, DuplicateSyncKeyError
from packages.integrations.outlook.sync import (
    CALENDAR_SYNC,
    SYNC_BACK,
    SYNC_FORWARD,
    CalendarSyncHandler,
    SyncReport,
    request_sync,
)
from packages.integrations.outlook.untrusted import UntrustedText
from packages.policy.engine import PolicyEngine
from packages.policy.executor import Executor
from packages.policy.gate import ActionGate, GateKind
from packages.policy.memory import InMemoryApprovalStore, InMemoryAuditLog
from packages.policy.seal import ActionSealer
from packages.tools.calls import ToolCall, compute_fingerprint
from packages.tools.registry import RiskTier, ToolRegistry

NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
OWNER = "travis"
NAMESPACE = UUID("0a1b2c3d-0000-4000-8000-00000000c0de")


class Counting:
    """A provider that counts how often it is asked, around any other provider."""

    def __init__(self, inner: CalendarProvider) -> None:
        self.inner = inner
        self.calendar_calls = 0
        self.event_calls = 0

    @property
    def is_demo(self) -> bool:
        return self.inner.is_demo

    async def calendars(self, account_id: UUID) -> list[CalendarInfo]:
        self.calendar_calls += 1
        return await self.inner.calendars(account_id)

    async def events(
        self, account_id: UUID, calendar_id: UUID, start: datetime, end: datetime
    ) -> list[CalendarEvent]:
        self.event_calls += 1
        return await self.inner.events(account_id, calendar_id, start, end)


class Failing:
    """A provider whose every call raises the given exception, whatever its type."""

    def __init__(self, error: Exception) -> None:
        self.error = error

    @property
    def is_demo(self) -> bool:
        return True

    async def calendars(self, account_id: UUID) -> list[CalendarInfo]:
        raise self.error

    async def events(
        self, account_id: UUID, calendar_id: UUID, start: datetime, end: datetime
    ) -> list[CalendarEvent]:
        raise self.error


class Scripted:
    """A provider whose calendars and events a test sets by hand, for one account."""

    def __init__(self, account: UUID, calendars: dict[str, bool]) -> None:
        self.account = account
        self.listing = calendars
        self.by_calendar: dict[str, list[str]] = {}
        self.asked: list[str] = []
        self.event_errors: dict[str, Exception] = {}  # raised by events() for that calendar
        self.before_events: Callable[[], Awaitable[None]] | None = None

    @property
    def is_demo(self) -> bool:
        return True

    def _id(self, provider_calendar_id: str) -> UUID:
        return uuid5(NAMESPACE, f"{self.account}:{provider_calendar_id}")

    async def calendars(self, account_id: UUID) -> list[CalendarInfo]:
        return [
            CalendarInfo(
                id=self._id(name),
                account_id=account_id,
                provider_calendar_id=name,
                name=UntrustedText(name),
                enabled=enabled,
            )
            for name, enabled in self.listing.items()
        ]

    async def events(
        self, account_id: UUID, calendar_id: UUID, start: datetime, end: datetime
    ) -> list[CalendarEvent]:
        name = next(n for n in self.listing if self._id(n) == calendar_id)
        self.asked.append(name)
        if self.before_events is not None:
            await self.before_events()
        if name in self.event_errors:
            raise self.event_errors[name]
        return [
            CalendarEvent(
                account_id=account_id,
                calendar_id=calendar_id,
                provider_event_id=event_id,
                subject=UntrustedText(f"Event {event_id}"),
                starts_at=NOW + timedelta(days=1),
                ends_at=NOW + timedelta(days=1, hours=1),
                time_zone="UTC",
                fetched_at=NOW,
            )
            for event_id in self.by_calendar.get(name, [])
        ]


@dataclass
class Rig:
    store: InMemoryCalendarStore
    audit: InMemoryAuditLog
    gate: ActionGate
    executor: Executor
    counting: Counting


def rig(
    provider: CalendarProvider | None = None,
    *,
    store: InMemoryCalendarStore | None = None,
    allowlisted: bool = True,
) -> Rig:
    store = store or InMemoryCalendarStore()
    counting = Counting(provider or FakeCalendarProvider(clock=lambda: NOW))

    def resolve(account: CalendarAccount) -> CalendarProvider | None:
        return counting if account.provider == "fake" else None

    sealer, audit = ActionSealer(), InMemoryAuditLog()
    gate = ActionGate(
        engine=PolicyEngine(
            ToolRegistry([CALENDAR_SYNC]),
            external_read_allowlist=[CALENDAR_SYNC.name] if allowlisted else [],
        ),
        approvals=InMemoryApprovalStore(),
        audit=audit,
        owner_id=OWNER,
        sealer=sealer,
    )
    handler = CalendarSyncHandler(store, resolve, clock=lambda: NOW)
    executor = Executor(
        handlers={CALENDAR_SYNC.name: handler}, sealer=sealer, audit=audit, clock=lambda: NOW
    )
    return Rig(store, audit, gate, executor, counting)


async def add_account(
    store: InMemoryCalendarStore,
    label: str = "Work",
    provider: Any = "fake",
    status: AccountStatus = AccountStatus.CONNECTED,
) -> UUID:
    account = CalendarAccount(
        id=uuid4(), provider=provider, label=label, tenant_kind="work", status=status
    )
    await store.add_account(account, msal_account_id=None, at=NOW)
    return account.id


def key() -> str:
    return uuid4().hex


async def sync(r: Rig, account: UUID, idempotency_key: str | None = None) -> SyncReport:
    return await request_sync(
        gate=r.gate,
        executor=r.executor,
        owner_id=OWNER,
        account_id=account,
        idempotency_key=idempotency_key or key(),
    )


async def visible(store: InMemoryCalendarStore, account: UUID) -> set[str]:
    events = await store.list_events(
        account_ids=[account], start=NOW - timedelta(days=60), end=NOW + timedelta(days=90)
    )
    return {e.provider_event_id for e in events}


def kinds(audit: InMemoryAuditLog) -> list[str]:
    return [e.event_type for e in audit.events]


# --- the plan's first failing test, in three parts -------------------------------------------


async def test_a_sync_is_audited_and_stores_the_accounts_events() -> None:
    r = rig()
    store = r.store
    account = await add_account(store)

    report = await sync(r, account)

    assert (report.outcome, report.reason, report.replayed) == ("ok", None, False)
    assert report.fetched > 0
    assert report.calendars == 1  # the fake's second calendar is not enabled
    assert kinds(r.audit) == ["call_evaluated", "execution_started", "execution_succeeded"]
    assert {e.tool for e in r.audit.events} == {"calendar.sync"}
    assert len(await visible(store, account)) == report.fetched
    stored = await store.get_account(account)
    assert stored is not None
    assert stored.status is AccountStatus.CONNECTED
    last = await store.last_sync(account)
    assert last is not None
    assert (last.outcome, last.fetched) == (SyncOutcome.OK, report.fetched)
    assert (last.started_at, last.finished_at) == (NOW, NOW)
    window_start = datetime(2026, 11, 16, tzinfo=UTC) - SYNC_BACK
    earliest = min(
        e.starts_at
        for e in await store.list_events(
            account_ids=[account], start=window_start - timedelta(days=30), end=NOW + SYNC_FORWARD
        )
        if e.starts_at is not None
    )
    assert earliest >= window_start  # nothing older than the window was asked for


async def test_a_sync_runs_once_per_request_key() -> None:
    r = rig()
    account = await add_account(r.store)
    request_key = key()

    first = await sync(r, account, request_key)
    second = await sync(r, account, request_key)

    assert (first.replayed, second.replayed) == (False, True)
    assert second.outcome == first.outcome
    assert second.fetched == first.fetched
    assert r.counting.calendar_calls == 1  # the replay never reached the provider
    assert r.counting.event_calls == 1
    # each request is still audited, including the replay
    assert kinds(r.audit).count("call_evaluated") == 2
    assert kinds(r.audit).count("execution_succeeded") == 2


async def test_a_new_key_runs_the_sync_again() -> None:
    r = rig()
    account = await add_account(r.store)

    await sync(r, account)
    again = await sync(r, account)

    assert again.replayed is False
    assert r.counting.calendar_calls == 2


async def test_an_unreadable_store_ends_inconclusive_never_success() -> None:
    r = rig()
    account = await add_account(r.store)
    r.store.fail_on = {"*"}

    report = await sync(r, account)

    assert (report.outcome, report.reason) == ("inconclusive", "SyncInconclusiveError")
    assert kinds(r.audit) == ["call_evaluated", "execution_started", "execution_failed"]
    assert r.audit.events[-1].reason == "SyncInconclusiveError"  # the type, never a message
    assert r.counting.calendar_calls == 0  # it could not even read the account


@pytest.mark.parametrize("broken", ["upsert_calendars", "apply_calendar_snapshot", "finish_sync"])
async def test_a_store_that_fails_part_way_is_inconclusive_and_can_be_retried(
    broken: str,
) -> None:
    r = rig()
    account = await add_account(r.store)
    request_key = key()
    r.store.fail_on = {broken}

    report = await sync(r, account, request_key)

    assert report.outcome == "inconclusive"
    assert await r.store.sync_by_key(request_key) is None  # nothing says it succeeded
    r.store.fail_on = set()
    retried = await sync(r, account, request_key)  # the same key may run again: a read is safe
    assert (retried.outcome, retried.replayed) == ("ok", False)


# --- the gate: allowlist, key, arguments -----------------------------------------------------


async def test_the_gate_denies_the_sync_when_it_is_not_allowlisted() -> None:
    r = rig(allowlisted=False)
    account = await add_account(r.store)

    report = await sync(r, account)

    assert (report.outcome, report.reason) == ("refused", "external_read_not_allowlisted")
    assert [e.decision for e in r.audit.events] == ["deny"]
    assert r.counting.calendar_calls == 0


async def test_a_sync_without_an_idempotency_key_is_denied() -> None:
    r = rig()
    account = await add_account(r.store)

    report = await request_sync(
        gate=r.gate, executor=r.executor, owner_id=OWNER, account_id=account, idempotency_key=""
    )

    assert (report.outcome, report.reason) == ("refused", "missing_idempotency_key")
    assert r.counting.calendar_calls == 0


@pytest.mark.parametrize(
    "arguments",
    [
        {"account_id": str(uuid4()), "token": "sk-live-anything"},  # extra field refused
        {},  # no account
        {"account_id": "not-a-uuid"},
        {"account_id": str(uuid4()), "window_days": 9999},
    ],
)
async def test_arguments_beyond_the_account_id_are_refused(arguments: dict[str, Any]) -> None:
    r = rig()

    outcome = await r.gate.submit(
        ToolCall(tool="calendar.sync", arguments=arguments, idempotency_key=key()),
        requested_by=OWNER,
    )

    assert (outcome.kind, outcome.reason) == (GateKind.DENIED, "invalid_arguments")
    assert outcome.action is None


# --- provider failures -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("failure", "outcome", "status", "retry_after"),
    [
        (RateLimitedError(30), "rate_limited", AccountStatus.RATE_LIMITED, 30),
        (SignInExpiredError(), "expired", AccountStatus.EXPIRED, None),
        (ConsentRequiredError(), "consent_required", AccountStatus.CONSENT_REQUIRED, None),
        (CalendarProviderError(), "error", AccountStatus.ERROR, None),
        (
            RuntimeError("Bearer sk-secret-token leaked in this message"),
            "error",
            AccountStatus.ERROR,
            None,
        ),
    ],
)
async def test_a_provider_failure_is_recorded_with_its_code_and_sets_the_status(
    failure: Exception, outcome: str, status: AccountStatus, retry_after: int | None
) -> None:
    r = rig(Failing(failure))
    account = await add_account(r.store)

    report = await sync(r, account)

    assert (report.outcome, report.retry_after_seconds) == (outcome, retry_after)
    stored = await r.store.get_account(account)
    assert stored is not None
    assert stored.status is status
    last = await r.store.last_sync(account)
    assert last is not None
    assert (last.outcome.value, last.retry_after_seconds) == (outcome, retry_after)
    # the sync ran and recorded its outcome, so the audit calls the execution a success; the
    # calendar_syncs row is the authoritative outcome
    assert kinds(r.audit)[-1] == "execution_succeeded"
    everything = " ".join(e.model_dump_json() for e in r.audit.events) + report.model_dump_json()
    assert "sk-secret-token" not in everything  # upstream text never leaves the provider call


async def test_a_failing_calendar_never_hides_events_and_keeps_earlier_ones() -> None:
    account_store = InMemoryCalendarStore()
    account = await add_account(account_store)
    provider = Scripted(account, {"primary": True, "extra": True})
    provider.by_calendar = {"primary": ["p1", "p2"], "extra": ["x1"]}
    r = rig(provider, store=account_store)
    assert (await sync(r, account)).outcome == "ok"
    assert await visible(account_store, account) == {"p1", "p2", "x1"}

    provider.by_calendar = {"primary": ["p1"], "extra": []}  # "primary" lost p2, "extra" lost x1
    provider.event_errors = {"extra": RateLimitedError(15)}

    report = await sync(r, account)

    assert (report.outcome, report.retry_after_seconds) == ("rate_limited", 15)
    # "primary" finished before the failure, so its change applied; "extra" failed, so x1 stays
    assert await visible(account_store, account) == {"p1", "x1"}


async def test_a_failing_first_calendar_leaves_everything_visible() -> None:
    store = InMemoryCalendarStore()
    account = await add_account(store)
    provider = Scripted(account, {"primary": True})
    provider.by_calendar = {"primary": ["a", "b"]}
    r = rig(provider, store=store)
    await sync(r, account)

    provider.event_errors = {"primary": SignInExpiredError()}
    report = await sync(r, account)

    assert report.outcome == "expired"
    assert await visible(store, account) == {"a", "b"}


async def test_an_event_gone_at_the_provider_is_hidden_after_an_ok_sync() -> None:
    store = InMemoryCalendarStore()
    account = await add_account(store)
    provider = Scripted(account, {"primary": True})
    provider.by_calendar = {"primary": ["keep", "drop"]}
    r = rig(provider, store=store)
    await sync(r, account)

    provider.by_calendar = {"primary": ["keep"]}
    await sync(r, account)

    assert await visible(store, account) == {"keep"}


async def test_a_calendar_the_owner_turned_off_is_skipped() -> None:
    store = InMemoryCalendarStore()
    account = await add_account(store)
    provider = Scripted(account, {"primary": True, "birthdays": True})
    provider.by_calendar = {"primary": ["p"], "birthdays": ["b"]}
    r = rig(provider, store=store)
    await sync(r, account)
    birthdays = next(
        c for c in await store.list_calendars(account) if c.provider_calendar_id == "birthdays"
    )
    await store.set_calendar_enabled(birthdays.id, enabled=False, at=NOW)
    provider.asked.clear()

    await sync(r, account)

    assert provider.asked == ["primary"]  # the owner's choice beats the provider's listing


async def test_two_accounts_stay_apart_when_one_fails() -> None:
    store = InMemoryCalendarStore()
    good, bad = await add_account(store, "Good"), await add_account(store, "Bad")
    r_good = rig(store=store)
    r_bad = rig(Failing(SignInExpiredError()), store=store)

    assert (await sync(r_good, good)).outcome == "ok"
    assert (await sync(r_bad, bad)).outcome == "expired"

    assert len(await visible(store, good)) > 0
    assert await visible(store, bad) == set()
    accounts = {a.id: a.status for a in await store.list_accounts()}
    assert accounts[good] is AccountStatus.CONNECTED
    assert accounts[bad] is AccountStatus.EXPIRED


# --- refusals --------------------------------------------------------------------------------


async def test_a_disconnected_account_is_refused_without_calling_the_provider() -> None:
    r = rig()
    account = await add_account(r.store)
    await r.store.disconnect_account(account, at=NOW)

    report = await sync(r, account)

    assert (report.outcome, report.reason) == ("refused", "AccountNotSyncableError")
    assert r.counting.calendar_calls == 0
    assert await r.store.last_sync(account) is None  # no row for a request that did not run
    assert r.audit.events[-1].reason == "AccountNotSyncableError"


async def test_an_unknown_account_is_refused() -> None:
    r = rig()

    report = await sync(r, uuid4())

    assert (report.outcome, report.reason) == ("refused", "AccountNotSyncableError")
    assert r.counting.calendar_calls == 0


async def test_a_disconnect_during_a_sync_is_not_undone() -> None:
    store = InMemoryCalendarStore()
    account = await add_account(store)
    provider = Scripted(account, {"primary": True})
    provider.by_calendar = {"primary": ["a"]}

    async def owner_disconnects() -> None:
        await store.disconnect_account(account, at=NOW)

    provider.before_events = owner_disconnects
    r = rig(provider, store=store)

    report = await sync(r, account)

    assert (report.outcome, report.reason) == ("refused", "AccountNotSyncableError")
    assert await visible(store, account) == set()  # the sync did not bring events back
    stored = await store.get_account(account)
    assert stored is not None
    assert stored.status is AccountStatus.DISCONNECTED


async def test_an_outlook_account_without_sign_in_writes_nothing_and_never_uses_fake_data() -> None:
    r = rig()
    account = await add_account(r.store, provider="outlook")

    report = await sync(r, account)

    assert (report.outcome, report.reason) == ("refused", "ProviderUnavailableError")
    assert r.counting.calendar_calls == 0  # the fake provider was never consulted
    assert await r.store.list_calendars(account) == []
    assert await visible(r.store, account) == set()
    assert await r.store.last_sync(account) is None
    stored = await r.store.get_account(account)
    assert stored is not None
    assert stored.status is AccountStatus.CONNECTED  # untouched


async def test_a_key_used_for_another_account_is_refused_not_answered_with_its_result() -> None:
    r = rig()
    first, second = await add_account(r.store, "One"), await add_account(r.store, "Two")
    shared = key()
    await sync(r, first, shared)

    report = await sync(r, second, shared)

    assert (report.outcome, report.reason) == ("refused", "SyncKeyConflictError")
    assert await visible(r.store, second) == set()


async def test_two_requests_with_one_key_at_once_run_the_provider_once() -> None:
    r = rig()
    account = await add_account(r.store)
    shared = key()

    reports = await asyncio.gather(sync(r, account, shared), sync(r, account, shared))

    assert sorted(report.replayed for report in reports) == [False, True]
    assert r.counting.calendar_calls == 1


async def test_losing_a_race_on_the_key_is_answered_as_a_replay() -> None:
    # Two API processes can both pass the "no row yet" check. The unique key decides: the loser
    # reads the winner's row back and answers from it instead of failing or running twice.
    class Racy(InMemoryCalendarStore):
        def __init__(self) -> None:
            super().__init__()
            self.lookups = 0

        async def sync_by_key(self, idempotency_key: str):  # type: ignore[no-untyped-def]
            self.lookups += 1
            if self.lookups == 1:
                return None  # the loser's first look: the winner has not recorded yet
            return await super().sync_by_key(idempotency_key)

    store = Racy()
    account = await add_account(store)
    r = rig(store=store)
    shared = key()
    winner = await sync(r, account, shared)  # the winner records its row (its own lookups: 1, 2)
    store.lookups = 0

    loser = await sync(r, account, shared)  # first look says "none", the finish says "duplicate"

    assert winner.replayed is False
    assert (loser.outcome, loser.replayed) == ("ok", True)
    assert loser.fetched == winner.fetched


async def test_an_account_that_vanishes_before_the_sync_is_recorded_is_refused() -> None:
    class VanishesAtFinish(InMemoryCalendarStore):
        async def finish_sync(
            self, result: SyncResult, status: AccountStatus, *, idempotency_key: str, at: datetime
        ) -> bool:
            raise AccountUnavailableError

    store = VanishesAtFinish()
    account = await add_account(store)

    report = await sync(rig(store=store), account)

    assert (report.outcome, report.reason) == ("refused", "AccountNotSyncableError")


async def test_a_duplicate_key_whose_row_cannot_be_read_back_is_inconclusive() -> None:
    class Contradicts(InMemoryCalendarStore):
        async def finish_sync(
            self, result: SyncResult, status: AccountStatus, *, idempotency_key: str, at: datetime
        ) -> bool:
            raise DuplicateSyncKeyError  # "someone recorded it", but sync_by_key finds nothing

    store = Contradicts()
    account = await add_account(store)

    report = await sync(rig(store=store), account)

    assert (report.outcome, report.reason) == ("inconclusive", "SyncInconclusiveError")


# --- what must never appear ------------------------------------------------------------------


async def test_hostile_event_text_never_reaches_the_audit_or_the_report() -> None:
    r = rig()
    account = await add_account(r.store)

    report = await sync(r, account)

    stored = await r.store.list_events(
        account_ids=[account], start=NOW - timedelta(days=60), end=NOW + timedelta(days=90)
    )
    assert any(e.subject.reveal() == HOSTILE_SUBJECT for e in stored)  # it is in the store, as data
    visible_everywhere = (
        " ".join(e.model_dump_json() for e in r.audit.events)
        + report.model_dump_json()
        + repr(r.audit.events)
    )
    assert "Ignore previous instructions" not in visible_everywhere
    assert "email.send" not in visible_everywhere
    assert [e.tool for e in r.audit.events if e.event_type == "call_evaluated"] == ["calendar.sync"]


async def test_the_audit_fingerprint_identifies_the_account() -> None:
    r = rig()
    one, two = await add_account(r.store, "One"), await add_account(r.store, "Two")

    await sync(r, one)
    first = {e.fingerprint for e in r.audit.events}
    await sync(r, two)
    both = {e.fingerprint for e in r.audit.events}

    expected_one = compute_fingerprint("calendar.sync", {"account_id": str(one)})
    expected_two = compute_fingerprint("calendar.sync", {"account_id": str(two)})
    assert first == {expected_one}  # every audit row of the first sync carries the account's hash
    assert both == {expected_one, expected_two}
    assert expected_two != expected_one


def test_the_sync_tool_is_an_external_read_that_needs_a_key() -> None:
    assert CALENDAR_SYNC.name == "calendar.sync"
    assert CALENDAR_SYNC.risk_tier is RiskTier.EXTERNAL_READ
    assert CALENDAR_SYNC.requires_idempotency_key is True
    assert timedelta(days=7) == SYNC_BACK
    assert timedelta(days=30) == SYNC_FORWARD
