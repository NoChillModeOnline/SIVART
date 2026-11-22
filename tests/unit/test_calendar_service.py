"""MonthService: a month across connections, each loaded independently (ADR 0007)."""

import asyncio
from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from packages.calendar.models import CalendarEvent, ConnectionStatus
from packages.calendar.provider import ProviderError, ReconnectRequiredError
from packages.calendar.service import FRESH_SECONDS, MonthService
from tests.calendar_rig import NOW, OWNER, Clock, Gated, Scripted, add_connection, gated, timed

NOV_3 = datetime(2026, 11, 3, 9, 0, tzinfo=UTC)


def service(rig: Gated, clock: Clock) -> MonthService:
    return MonthService(
        store=rig.store, gate=rig.gate, executor=rig.executor, owner_id=OWNER, clock=clock
    )


async def test_outlook_and_google_connections_show_together_in_one_month() -> None:
    clock = Clock()
    rig = gated(clock=clock)
    outlook = await add_connection(rig.store, "outlook", label="Work", email="me@work.example")
    google = await add_connection(rig.store, "google", label="Gmail", email="me@gmail.com")
    graph, google_api = Scripted(), Scripted()
    graph.by_calendar["primary"] = [timed("standup", NOV_3)]
    google_api.by_calendar["primary"] = [timed("dentist", NOV_3 + timedelta(hours=3))]
    rig.providers[outlook.id], rig.providers[google.id] = graph, google_api

    view = await service(rig, clock).load([outlook, google], "2026-11")

    assert [e.provider_event_id for e in view.events] == ["standup", "dentist"]
    assert {e.connection_id for e in view.events} == {outlook.id, google.id}
    assert {c.state for c in view.connections} == {"fetched"}


async def test_a_fresh_month_is_served_from_the_store_without_asking_the_provider() -> None:
    clock = Clock()
    rig = gated(clock=clock)
    conn = await add_connection(rig.store)
    provider = Scripted()
    rig.providers[conn.id] = provider
    months = service(rig, clock)

    await months.load([conn], "2026-11")
    again = await months.load([conn], "2026-11")

    assert provider.calendar_calls == 1
    assert again.connections[0].state == "cached"
    clock.now = NOW + timedelta(seconds=FRESH_SECONDS + 1)
    later = await months.load([conn], "2026-11")
    assert later.connections[0].state == "fetched"
    assert provider.calendar_calls == 2


async def test_an_explicit_refresh_fetches_even_a_fresh_month_once_per_key() -> None:
    clock = Clock()
    rig = gated(clock=clock)
    conn = await add_connection(rig.store)
    provider = Scripted()
    rig.providers[conn.id] = provider
    months = service(rig, clock)
    await months.load([conn], "2026-11")

    await months.load([conn], "2026-11", refresh_key="press-1")
    await months.load([conn], "2026-11", refresh_key="press-1")  # a retried press

    assert provider.calendar_calls == 2


async def test_an_expired_connection_keeps_its_last_month_and_others_keep_working() -> None:
    clock = Clock()
    rig = gated(clock=clock)
    work = await add_connection(rig.store, "outlook", label="Work")
    home = await add_connection(rig.store, "google", label="Home")
    work_provider, home_provider = Scripted(), Scripted()
    work_provider.by_calendar["primary"] = [timed("w", NOV_3)]
    home_provider.by_calendar["primary"] = [timed("h", NOV_3)]
    rig.providers[work.id], rig.providers[home.id] = work_provider, home_provider
    months = service(rig, clock)
    await months.load([work, home], "2026-11")

    clock.now = NOW + timedelta(hours=1)
    work_provider.list_error = ReconnectRequiredError()
    view = await months.load([work, home], "2026-11")

    states = {c.connection_id: c.state for c in view.connections}
    assert states == {work.id: "needs_sign_in", home.id: "fetched"}
    assert {e.provider_event_id for e in view.events} == {"w", "h"}  # last good month kept
    stored = await rig.store.get_connection(work.id)
    assert stored is not None
    assert stored.status is ConnectionStatus.RECONNECT_REQUIRED


async def test_a_connection_that_needs_sign_in_is_not_asked_again_until_refreshed() -> None:
    clock = Clock()
    rig = gated(clock=clock)
    conn = await add_connection(rig.store, status=ConnectionStatus.RECONNECT_REQUIRED)
    provider = Scripted()
    rig.providers[conn.id] = provider

    view = await service(rig, clock).load([conn], "2026-11")

    assert view.connections[0].state == "needs_sign_in"
    assert provider.calendar_calls == 0


async def test_a_provider_outage_is_reported_without_failing_the_month() -> None:
    clock = Clock()
    rig = gated(clock=clock)
    down, up = await add_connection(rig.store), await add_connection(rig.store)
    broken, working = Scripted(), Scripted()
    broken.list_error = ProviderError()
    working.by_calendar["primary"] = [timed("ok", NOV_3)]
    rig.providers[down.id], rig.providers[up.id] = broken, working

    view = await service(rig, clock).load([down, up], "2026-11")

    states = {c.connection_id: c.state for c in view.connections}
    assert states == {down.id: "failed", up.id: "fetched"}
    assert [e.provider_event_id for e in view.events] == ["ok"]


async def test_a_store_that_fails_for_one_connection_does_not_fail_the_others() -> None:
    clock = Clock()
    rig = gated(clock=clock)
    conn = await add_connection(rig.store)
    rig.providers[conn.id] = Scripted()
    rig.store.fail_on.add("last_fetch")

    view = await service(rig, clock).load([conn], "2026-11")

    assert view.connections[0].state == "failed"


async def test_each_month_is_its_own_fetch() -> None:
    clock = Clock()
    rig = gated(clock=clock)
    conn = await add_connection(rig.store)
    provider = Scripted()
    provider.by_calendar["primary"] = [timed("dec", datetime(2026, 12, 10, tzinfo=UTC))]
    rig.providers[conn.id] = provider
    months = service(rig, clock)

    nov = await months.load([conn], "2026-11")
    dec = await months.load([conn], "2026-12")

    assert provider.calendar_calls == 2
    assert [e.provider_event_id for e in dec.events] == ["dec"]
    assert [e.provider_event_id for e in nov.events] == ["dec"]  # Scripted ignores the window


# --- one slow or broken account never holds up another (Codex P1) -------------------------------


def quick(rig: Gated, clock: Clock, deadline: float = 0.05) -> MonthService:
    return MonthService(
        store=rig.store,
        gate=rig.gate,
        executor=rig.executor,
        owner_id=OWNER,
        clock=clock,
        deadline_seconds=deadline,
    )


async def test_a_slow_account_is_pending_and_never_delays_the_others() -> None:
    clock = Clock()
    rig = gated(clock=clock)
    slow, fast = await add_connection(rig.store), await add_connection(rig.store)
    stuck, working = Scripted(), Scripted()
    stuck.hold = asyncio.Event()
    working.by_calendar["primary"] = [timed("fast", NOV_3)]
    rig.providers[slow.id], rig.providers[fast.id] = stuck, working
    months = quick(rig, clock)

    view = await months.load([slow, fast], "2026-11")

    states = {c.connection_id: c.state for c in view.connections}
    assert states == {slow.id: "pending", fast.id: "fetched"}
    assert [e.provider_event_id for e in view.events] == ["fast"]

    stuck.by_calendar["primary"] = [timed("slow", NOV_3)]
    stuck.hold.set()  # the fetch kept running in the background and now finishes
    await months.settle()
    later = await months.load([slow], "2026-11")
    assert later.connections[0].state == "cached"
    assert [e.provider_event_id for e in later.events] == ["slow"]
    assert stuck.calendar_calls == 1  # the second load joined, it did not refetch


async def test_a_second_view_joins_a_fetch_that_is_still_running() -> None:
    clock = Clock()
    rig = gated(clock=clock)
    conn = await add_connection(rig.store)
    provider = Scripted()
    provider.hold = asyncio.Event()
    rig.providers[conn.id] = provider
    months = quick(rig, clock)

    first, second = await asyncio.gather(
        months.load([conn], "2026-11"), months.load([conn], "2026-11")
    )
    provider.hold.set()
    await months.settle()

    assert first.connections[0].state == second.connections[0].state == "pending"
    assert provider.calendar_calls == 1


async def test_an_unreadable_month_fails_only_that_account(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = Clock()
    rig = gated(clock=clock)
    bad, good = await add_connection(rig.store), await add_connection(rig.store)
    working = Scripted()
    working.by_calendar["primary"] = [timed("g", NOV_3)]
    rig.providers[bad.id], rig.providers[good.id] = Scripted(), working
    real = rig.store.month_events

    async def flaky(ids: Collection[UUID], month: str) -> list[CalendarEvent]:
        if bad.id in ids:
            raise RuntimeError
        return await real(ids, month)

    monkeypatch.setattr(rig.store, "month_events", flaky)

    view = await quick(rig, clock, deadline=5).load([bad, good], "2026-11")

    states = {c.connection_id: c.state for c in view.connections}
    assert states == {bad.id: "failed", good.id: "fetched"}
    assert [e.provider_event_id for e in view.events] == ["g"]
