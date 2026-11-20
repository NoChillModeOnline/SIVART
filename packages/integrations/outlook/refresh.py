"""Schedule one audited calendar refresh per account and slot through the policy gate."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from uuid import UUID

import structlog
from pydantic import BaseModel, ConfigDict

from packages.core.clock import utc_now
from packages.integrations.outlook.models import AccountStatus, CalendarAccount
from packages.integrations.outlook.store import CalendarStore
from packages.integrations.outlook.sync import SyncReport, request_sync
from packages.policy.executor import Executor
from packages.policy.gate import ActionGate

log = structlog.get_logger(__name__)

MIN_INTERVAL_SECONDS = 300  # a floor, so a typo cannot hammer a provider
KEY_PREFIX = "auto"
SHUTDOWN_GRACE_SECONDS = 10.0  # how long shutdown lets a running tick finish

# These accounts need owner action before another refresh.
_SKIPPED = frozenset(
    {AccountStatus.DISCONNECTED, AccountStatus.EXPIRED, AccountStatus.CONSENT_REQUIRED}
)


def refresh_slot(now: datetime, interval_seconds: int) -> int:
    return int(now.timestamp()) // interval_seconds


def refresh_key(account_id: UUID, slot: int) -> str:
    """Stable per account and slot. Well under the 128-character key limit."""
    return f"{KEY_PREFIX}:{account_id}:{slot}"


class RefreshTick(BaseModel):
    """What one tick did, as counts only."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    skipped: bool = False  # the previous tick was still running
    considered: int = 0
    already_done: int = 0
    waiting: int = 0
    synced: int = 0
    refused: int = 0
    failed: int = 0


class AutoRefresher:
    def __init__(
        self,
        *,
        store: CalendarStore,
        gate: ActionGate,
        executor: Executor,
        owner_id: str,
        interval_seconds: int,
        clock: Callable[[], datetime] = utc_now,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._store = store
        self._gate = gate
        self._executor = executor
        self._owner_id = owner_id
        self._interval = max(interval_seconds, MIN_INTERVAL_SECONDS)
        self._clock = clock
        self._sleep = sleep
        self._running = asyncio.Lock()

    @property
    def interval_seconds(self) -> int:
        return self._interval

    async def _waiting_out_rate_limit(self, account: CalendarAccount, now: datetime) -> bool:
        if account.status is not AccountStatus.RATE_LIMITED:
            return False
        last = await self._store.last_sync(account.id)
        if last is None or last.retry_after_seconds is None:
            return False
        return now < last.finished_at + timedelta(seconds=last.retry_after_seconds)

    async def run_once(self) -> RefreshTick:
        if self._running.locked():  # never overlap a tick that is still going
            return RefreshTick(skipped=True)
        async with self._running:
            return await self._tick()

    async def _tick(self) -> RefreshTick:
        considered = already_done = waiting = synced = refused = failed = 0
        now = self._clock()
        slot = refresh_slot(now, self._interval)
        try:
            accounts = await self._store.list_accounts()
        except Exception as exc:  # boundary: an unreadable store ends the tick, never the loop
            log.warning("calendar.refresh_list_failed", error_type=type(exc).__name__)
            return RefreshTick(failed=1)
        for account in accounts:
            if account.provider == "fake" or account.status in _SKIPPED:
                continue
            considered += 1
            key = refresh_key(account.id, slot)
            try:
                if await self._store.sync_by_key(key) is not None:
                    already_done += 1
                elif await self._waiting_out_rate_limit(account, now):
                    waiting += 1
                else:
                    report = await self._refresh(account.id, key)
                    if report.outcome == "refused":
                        refused += 1
                    elif report.outcome == "ok":
                        synced += 1
                    else:
                        failed += 1
            except Exception as exc:  # boundary: one account's failure must not stop the others
                failed += 1
                log.warning("calendar.refresh_failed", error_type=type(exc).__name__)
        return RefreshTick(
            considered=considered,
            already_done=already_done,
            waiting=waiting,
            synced=synced,
            refused=refused,
            failed=failed,
        )

    async def _refresh(self, account_id: UUID, key: str) -> SyncReport:
        return await request_sync(
            gate=self._gate,
            executor=self._executor,
            owner_id=self._owner_id,
            account_id=account_id,
            idempotency_key=key,
        )

    def start(self) -> Callable[[], Awaitable[Callable[[], Awaitable[None]]]]:
        """A lifespan starter: begins the loop and returns the function that stops it."""

        async def starter() -> Callable[[], Awaitable[None]]:
            stop = asyncio.Event()
            task = asyncio.create_task(self.run(stop))

            async def stopper() -> None:
                stop.set()
                # A tick parked in a blocked provider call must not hold shutdown forever. After
                # the grace period the tick is cancelled; its worker thread may still finish later.
                await asyncio.wait({task}, timeout=SHUTDOWN_GRACE_SECONDS)
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)

            return stopper

        return starter

    async def run(self, stop: asyncio.Event) -> None:
        """Tick at the start and then at each slot boundary, until stopped."""
        while not stop.is_set():
            await self.run_once()
            wait = self._interval - (int(self._clock().timestamp()) % self._interval)
            sleeper = asyncio.ensure_future(self._sleep(wait))
            stopper = asyncio.ensure_future(stop.wait())
            _done, pending = await asyncio.wait(
                {sleeper, stopper}, return_when=asyncio.FIRST_COMPLETED
            )
            for task in pending:
                task.cancel()
            await asyncio.gather(sleeper, stopper, return_exceptions=True)
