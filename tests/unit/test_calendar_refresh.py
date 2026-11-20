"""Automatic calendar refresh: through the real gate and executor, in memory, no network."""

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from packages.integrations.outlook import refresh
from packages.integrations.outlook.fake import FakeCalendarProvider
from packages.integrations.outlook.memory import InMemoryCalendarStore
from packages.integrations.outlook.models import (
    AccountStatus,
    CalendarAccount,
    CalendarEvent,
    CalendarInfo,
    SyncOutcome,
    SyncResult,
)
from packages.integrations.outlook.provider import CalendarProvider
from packages.integrations.outlook.refresh import (
    MIN_INTERVAL_SECONDS,
    AutoRefresher,
    refresh_key,
    refresh_slot,
)
from packages.integrations.outlook.sync import CALENDAR_SYNC, CalendarSyncHandler
from packages.policy.engine import PolicyEngine
from packages.policy.executor import Executor
from packages.policy.gate import ActionGate
from packages.policy.memory import InMemoryApprovalStore, InMemoryAuditLog
from packages.policy.seal import ActionSealer
from packages.tools.registry import ToolRegistry

NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
INTERVAL = 900


class Counting:
    def __init__(self, inner: CalendarProvider) -> None:
        self.inner = inner
        self.calls = 0
        self.gate: asyncio.Event | None = None  # when set, events() waits for it

    @property
    def is_demo(self) -> bool:
        return True

    async def calendars(self, account_id: UUID) -> list[CalendarInfo]:
        self.calls += 1
        return await self.inner.calendars(account_id)

    async def events(
        self, account_id: UUID, calendar_id: UUID, start: datetime, end: datetime
    ) -> list[CalendarEvent]:
        if self.gate is not None:
            await self.gate.wait()
        return await self.inner.events(account_id, calendar_id, start, end)


@dataclass
class Rig:
    store: InMemoryCalendarStore
    audit: InMemoryAuditLog
    provider: Counting
    refresher: AutoRefresher
    clock: list[datetime]
    gate: ActionGate
    executor: Executor


def rig(*, allowlisted: bool = True, interval: int = INTERVAL) -> Rig:
    store = InMemoryCalendarStore()
    provider = Counting(FakeCalendarProvider(clock=lambda: NOW))
    clock = [NOW]
    sealer, audit = ActionSealer(), InMemoryAuditLog()

    def resolve(account: CalendarAccount) -> CalendarProvider | None:
        return provider if account.provider == "outlook" else None

    gate = ActionGate(
        engine=PolicyEngine(
            ToolRegistry([CALENDAR_SYNC]),
            external_read_allowlist=[CALENDAR_SYNC.name] if allowlisted else [],
        ),
        approvals=InMemoryApprovalStore(),
        audit=audit,
        owner_id="owner",
        sealer=sealer,
    )
    handler = CalendarSyncHandler(store, resolve, clock=lambda: clock[0])
    executor = Executor(
        handlers={CALENDAR_SYNC.name: handler}, sealer=sealer, audit=audit, clock=lambda: clock[0]
    )
    refresher = AutoRefresher(
        store=store,
        gate=gate,
        executor=executor,
        owner_id="owner",
        interval_seconds=interval,
        clock=lambda: clock[0],
    )
    return Rig(store, audit, provider, refresher, clock, gate, executor)


async def add(
    store: InMemoryCalendarStore,
    provider: str = "outlook",
    status: AccountStatus = AccountStatus.CONNECTED,
) -> UUID:
    account = CalendarAccount(
        id=uuid4(),
        provider=provider,  # type: ignore[arg-type]
        label="A",
        tenant_kind="work",
        status=status,
    )
    await store.add_account(account, msal_account_id=None, at=NOW)
    return account.id


def test_slots_and_keys_are_deterministic() -> None:
    account = UUID(int=7)
    assert refresh_slot(NOW, INTERVAL) == refresh_slot(NOW + timedelta(seconds=5), INTERVAL)
    following = refresh_slot(NOW + timedelta(seconds=INTERVAL), INTERVAL)
    assert following == refresh_slot(NOW, INTERVAL) + 1
    assert refresh_key(account, 3) == refresh_key(account, 3) != refresh_key(account, 4)
    assert len(refresh_key(account, 10**9)) <= 128


def test_the_interval_has_a_floor() -> None:
    assert rig(interval=1).refresher.interval_seconds == MIN_INTERVAL_SECONDS


async def test_a_live_account_is_refreshed_once_per_slot() -> None:
    r = rig()
    account = await add(r.store)
    first = await r.refresher.run_once()
    again = await r.refresher.run_once()  # same slot: replayed from the recorded key, not re-read
    assert (first.considered, first.synced, first.already_done) == (1, 1, 0)
    assert (again.synced, again.already_done) == (0, 1)
    assert r.provider.calls == 1
    assert (await r.store.last_sync(account)) is not None
    assert [e.event_type for e in r.audit.events].count("execution_succeeded") == 1


async def test_the_next_slot_refreshes_again() -> None:
    r = rig()
    await add(r.store)
    await r.refresher.run_once()
    r.clock[0] = NOW + timedelta(seconds=INTERVAL)
    tick = await r.refresher.run_once()
    assert tick.synced == 1
    assert r.provider.calls == 2


async def test_demo_disconnected_and_owner_action_accounts_are_left_alone() -> None:
    r = rig()
    await add(r.store, provider="fake")
    await add(r.store, status=AccountStatus.DISCONNECTED)
    await add(r.store, status=AccountStatus.EXPIRED)
    await add(r.store, status=AccountStatus.CONSENT_REQUIRED)
    tick = await r.refresher.run_once()
    assert tick.considered == 0
    assert r.provider.calls == 0


async def test_a_rate_limited_account_waits_out_its_retry_time() -> None:
    r = rig()
    account = await add(r.store, status=AccountStatus.RATE_LIMITED)
    limited = SyncResult(
        account_id=account,
        outcome=SyncOutcome.RATE_LIMITED,
        fetched=0,
        retry_after_seconds=3600,
        started_at=NOW,
        finished_at=NOW,
    )
    await r.store.finish_sync(limited, AccountStatus.RATE_LIMITED, idempotency_key="x", at=NOW)
    r.clock[0] = NOW + timedelta(seconds=INTERVAL * 2)
    assert (await r.refresher.run_once()).waiting == 1
    assert r.provider.calls == 0
    r.clock[0] = NOW + timedelta(seconds=3601)
    assert (await r.refresher.run_once()).synced == 1


async def test_ticks_never_overlap() -> None:
    r = rig()
    await add(r.store)
    r.provider.gate = asyncio.Event()
    running = asyncio.create_task(r.refresher.run_once())
    await asyncio.sleep(0.01)  # the first tick is parked inside the provider
    assert (await r.refresher.run_once()).skipped is True
    r.provider.gate.set()
    assert (await running).synced == 1
    assert r.provider.calls == 1


async def test_a_refused_request_is_counted_and_reads_nothing() -> None:
    r = rig(allowlisted=False)  # the policy denies an external read that is not allowlisted
    await add(r.store)
    tick = await r.refresher.run_once()
    assert (tick.refused, tick.synced) == (1, 0)
    assert r.provider.calls == 0


async def test_an_unreadable_store_ends_the_tick_not_the_loop() -> None:
    r = rig()
    await add(r.store)
    r.store.fail_on = {"list_accounts"}
    assert (await r.refresher.run_once()).failed == 1
    r.store.fail_on = set()
    assert (await r.refresher.run_once()).synced == 1


async def test_one_account_failing_does_not_stop_the_others() -> None:
    r = rig()
    bad = await add(r.store)
    good = await add(r.store)
    original = r.store.sync_by_key

    async def flaky(key: str) -> SyncResult | None:
        if str(bad) in key:
            raise RuntimeError("secret detail")  # must never surface
        return await original(key)

    r.store.sync_by_key = flaky  # type: ignore[method-assign]
    tick = await r.refresher.run_once()
    assert (tick.failed, tick.synced) == (1, 1)
    assert await r.store.last_sync(good) is not None


async def test_the_loop_ticks_at_start_then_each_slot_and_stops() -> None:
    r = rig()
    await add(r.store)
    stop = asyncio.Event()
    waits: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        waits.append(seconds)
        r.clock[0] += timedelta(seconds=seconds)  # time jumps to the next slot boundary
        if len(waits) == 2:
            stop.set()

    looped = AutoRefresher(
        store=r.store,
        gate=r.gate,
        executor=r.executor,
        owner_id="owner",
        interval_seconds=INTERVAL,
        clock=lambda: r.clock[0],
        sleep=fake_sleep,
    )
    await asyncio.wait_for(looped.run(stop), timeout=5)
    assert r.provider.calls == 2  # start, then one slot later
    assert all(0 < w <= INTERVAL for w in waits)


async def test_start_returns_a_stopper() -> None:
    r = rig()
    stop = await r.refresher.start()()
    await stop()


async def test_shutdown_does_not_wait_forever_for_a_blocked_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(refresh, "SHUTDOWN_GRACE_SECONDS", 0.05)
    r = rig()
    await add(r.store)
    r.provider.gate = asyncio.Event()  # never set: the provider call is stuck
    stop = await r.refresher.start()()
    await asyncio.sleep(0.01)  # the first tick is parked inside the provider
    await asyncio.wait_for(stop(), timeout=2)


def test_setting_defaults_to_off_and_is_bounded() -> None:
    from pydantic import ValidationError

    from packages.core.settings import Settings

    assert Settings(_env_file=None).calendar_auto_refresh_minutes == 0  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        Settings(_env_file=None, calendar_auto_refresh_minutes=-1)  # type: ignore[call-arg]
