"""Automatic refresh: this month and next, per connection, through the gate (ADR 0007)."""

import asyncio
from datetime import timedelta

from packages.calendar.models import ConnectionStatus
from packages.calendar.provider import ProviderError, RateLimitedError
from packages.calendar.refresh import MIN_INTERVAL_SECONDS, AutoRefresher
from tests.calendar_rig import NOW, OWNER, Clock, Gated, Scripted, add_connection, gated


def refresher(rig: Gated, clock: Clock, interval: int = 900) -> AutoRefresher:
    return AutoRefresher(
        store=rig.store,
        gate=rig.gate,
        executor=rig.executor,
        owner_id=OWNER,
        interval_seconds=interval,
        clock=clock,
    )


async def test_a_tick_fetches_this_month_and_next_for_live_connections_only() -> None:
    clock = Clock()
    rig = gated(clock=clock)
    live = await add_connection(rig.store, "outlook")
    await add_connection(rig.store, "google", status=ConnectionStatus.RECONNECT_REQUIRED)
    await add_connection(rig.store, "google", status=ConnectionStatus.DISCONNECTED)
    await add_connection(rig.store, "demo")
    provider = Scripted()
    rig.providers[live.id] = provider

    tick = await refresher(rig, clock).run_once()

    assert (tick.considered, tick.fetched, tick.failed) == (1, 2, 0)
    months = {
        f.month
        for f in [await rig.store.last_fetch(live.id, m) for m in ("2026-11", "2026-12")]
        if f
    }
    assert months == {"2026-11", "2026-12"}


async def test_a_second_tick_in_the_same_slot_replays_instead_of_fetching() -> None:
    clock = Clock()
    rig = gated(clock=clock)
    conn = await add_connection(rig.store, "outlook")
    provider = Scripted()
    rig.providers[conn.id] = provider
    auto = refresher(rig, clock)

    await auto.run_once()
    await auto.run_once()

    assert provider.calendar_calls == 2  # two months, once each


async def test_a_rate_limited_connection_waits_out_its_retry_after() -> None:
    clock = Clock()
    rig = gated(clock=clock)
    conn = await add_connection(rig.store, "outlook")
    provider = Scripted()
    provider.list_error = RateLimitedError(3600)
    rig.providers[conn.id] = provider
    auto = refresher(rig, clock)
    await auto.run_once()

    clock.now = NOW + timedelta(seconds=MIN_INTERVAL_SECONDS * 3)
    tick = await auto.run_once()

    assert tick.waiting == 1
    assert provider.calendar_calls == 1


async def test_one_failing_connection_never_stops_the_others() -> None:
    clock = Clock()
    rig = gated(clock=clock)
    bad, good = (
        await add_connection(rig.store, "outlook"),
        await add_connection(rig.store, "google"),
    )
    broken = Scripted()
    broken.list_error = ProviderError()
    rig.providers[bad.id], rig.providers[good.id] = broken, Scripted()

    tick = await refresher(rig, clock).run_once()

    assert (tick.fetched, tick.failed) == (2, 1)


async def test_the_interval_has_a_floor() -> None:
    clock = Clock()
    assert refresher(gated(clock=clock), clock, interval=1).interval_seconds == MIN_INTERVAL_SECONDS


async def test_an_unreadable_store_ends_the_tick_not_the_loop() -> None:
    clock = Clock()
    rig = gated(clock=clock)
    rig.store.fail_on.add("list_connections")

    tick = await refresher(rig, clock).run_once()

    assert tick.failed == 1


async def test_the_loop_stops_when_asked() -> None:
    clock = Clock()
    rig = gated(clock=clock)
    starter = refresher(rig, clock).start()
    stop = await starter()
    await asyncio.sleep(0)
    await stop()
