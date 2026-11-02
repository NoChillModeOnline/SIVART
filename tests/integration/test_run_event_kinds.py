"""run_events accepts exactly the kinds the service writes. Needs `make services-up`."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from packages.runs.models import EventKind

pytestmark = pytest.mark.integration

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
async def owner(migrated_database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(migrated_database_url)
    yield engine
    await engine.dispose()


async def _insert_event(engine: AsyncEngine, kind: str) -> None:
    run_id = uuid4()
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO runs (id, skill_id, skill_version, manifest_hash, input, requested_by,"
                " status, created_at) VALUES (:id, 's', '1.0.0', 'h', '{}', 'o', 'queued', :at)"
            ),
            {"id": run_id, "at": NOW},
        )
        await connection.execute(
            text(
                "INSERT INTO run_events (run_id, seq, kind, source, payload, at)"
                " VALUES (:id, 1, :kind, 'system', '{}', :at)"
            ),
            {"id": run_id, "kind": kind, "at": NOW},
        )


@pytest.mark.parametrize("kind", [k.value for k in EventKind])
async def test_every_kind_the_service_can_write_is_accepted(owner: AsyncEngine, kind: str) -> None:
    await _insert_event(owner, kind)


async def test_the_unused_usage_kind_is_gone(owner: AsyncEngine) -> None:
    assert "usage" not in {k.value for k in EventKind}
    with pytest.raises(IntegrityError):
        await _insert_event(owner, "usage")
