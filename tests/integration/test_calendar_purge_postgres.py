"""The purge statements against real Postgres: only disconnected accounts are erased."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from packages.calendar.models import Connection
from packages.calendar.sql import SqlCalendarStore
from scripts.calendar_purge import COUNT_SQL, LOCK_SQL, PURGE_SQL
from tests.contract.test_calendar_store_contract import NOW, calendar, connect, event, fetch

pytestmark = pytest.mark.integration

TABLES = (
    "calendar_connections",
    "calendar_sources",
    "calendar_month_events",
    "calendar_month_fetches",
)


@pytest.fixture
async def owner(migrated_database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(migrated_database_url)
    async with engine.begin() as db:
        await db.execute(text(f"TRUNCATE {', '.join(TABLES)}"))
    yield engine
    await engine.dispose()


async def rows(owner: AsyncEngine) -> list[int]:
    async with owner.connect() as db:
        return [
            (await db.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()  # noqa: S608
            for table in TABLES
        ]


async def test_only_disconnected_accounts_are_erased(owner: AsyncEngine) -> None:
    store = SqlCalendarStore(owner)
    made: list[Connection] = []
    for key in ("gone", "kept"):
        connection = await connect(store, subject=key)
        (source,) = await store.upsert_sources(connection.id, [calendar(connection.id)], at=NOW)
        await store.apply_month(
            connection.id, source.id, "2026-11", [event(connection.id, source.id, "a", NOW)]
        )
        await store.record_fetch(
            fetch(connection.id, "2026-11"), connection.status, idempotency_key=key
        )
        made.append(connection)
    gone, kept = made
    await store.disconnect(gone.id, at=NOW)

    async with owner.begin() as db:
        await db.execute(text(LOCK_SQL))
        counts = dict((await db.execute(text(COUNT_SQL))).tuples().all())
        for statement in PURGE_SQL:
            await db.execute(text(statement))

    assert counts == {"connections": 1, "events": 1, "fetches": 1, "sources": 1}
    assert await rows(owner) == [1, 1, 1, 1]
    assert await store.get_connection(gone.id) is None
    assert await store.get_connection(kept.id) is not None
