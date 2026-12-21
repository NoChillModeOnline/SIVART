"""Behaviour every RunStore must share. The sql param needs `make services-up`."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from packages.policy.db import APP_ROLE
from packages.runs.memory import InMemoryRunStore
from packages.runs.models import (
    ArtifactRecord,
    EventKind,
    EventSource,
    NewRun,
    RunStatus,
    RunStore,
)
from packages.runs.sql import SqlRunStore

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


@pytest.fixture(params=["memory", pytest.param("sql", marks=pytest.mark.integration)])
async def store(request: pytest.FixtureRequest) -> AsyncIterator[RunStore]:
    if request.param == "memory":
        yield InMemoryRunStore()
        return
    url: str = request.getfixturevalue("migrated_database_url")
    owner = create_async_engine(url)
    async with owner.begin() as connection:
        # run_events rejects TRUNCATE by trigger; only the owner may lift that, and only here.
        await connection.execute(
            text("ALTER TABLE run_events DISABLE TRIGGER run_events_no_truncate")
        )
        await connection.execute(text("TRUNCATE runs, run_events, artifacts, run_proposals"))
        await connection.execute(
            text("ALTER TABLE run_events ENABLE TRIGGER run_events_no_truncate")
        )
    await owner.dispose()
    # Runs as the least-privilege application role, exactly as in production.
    engine = create_async_engine(url, connect_args={"server_settings": {"role": APP_ROLE}})
    yield SqlRunStore(engine)
    await engine.dispose()


def new_run(offset_seconds: int = 0) -> NewRun:
    return NewRun(
        id=uuid4(),
        skill_id="project-status",
        skill_version="1.0.0",
        manifest_hash="h" * 64,
        input={"root": "x"},
        requested_by="owner",
        created_at=NOW + timedelta(seconds=offset_seconds),
    )


async def test_create_then_get_round_trips_as_queued(store: RunStore) -> None:
    created = await store.create(new_run())
    fetched = await store.get(created.id)
    assert fetched == created
    assert created.status is RunStatus.QUEUED
    assert created.cancel_requested is False
    assert await store.get(uuid4()) is None


def child_run(parent_id: UUID, offset_seconds: int = 0) -> NewRun:
    return new_run(offset_seconds).model_copy(update={"parent_run_id": parent_id})


async def test_a_child_run_remembers_its_parent(store: RunStore) -> None:
    parent = await store.create(new_run())
    child = await store.create(child_run(parent.id, 1))
    assert child.parent_run_id == parent.id
    assert (await store.get(child.id)) == child
    assert (await store.get(parent.id)).parent_run_id is None  # type: ignore[union-attr]


async def test_claim_next_never_takes_a_child_run(store: RunStore) -> None:
    """A child is only ever started by its parent, so a stray queued child must not run alone."""
    parent = await store.create(new_run())
    await store.create(child_run(parent.id, 1))
    claimed = await store.claim_next(NOW)
    assert claimed is not None
    assert claimed.id == parent.id
    assert await store.claim_next(NOW) is None


async def test_claim_moves_exactly_one_queued_run_to_running(store: RunStore) -> None:
    parent = await store.create(new_run())
    child = await store.create(child_run(parent.id, 1))
    claimed = await store.claim(child.id, NOW)
    assert claimed is not None
    assert (claimed.id, claimed.status, claimed.started_at) == (child.id, RunStatus.RUNNING, NOW)
    assert (await store.get(parent.id)).status is RunStatus.QUEUED  # type: ignore[union-attr]
    assert await store.claim(child.id, NOW) is None  # already running
    assert await store.claim(uuid4(), NOW) is None  # unknown


async def test_list_recent_is_newest_first_and_limited(store: RunStore) -> None:
    await store.create(new_run(0))
    second = await store.create(new_run(1))
    third = await store.create(new_run(2))
    listed = await store.list_recent(limit=2)
    assert [r.id for r in listed] == [third.id, second.id]


async def test_claim_next_takes_the_oldest_queued_run_once(store: RunStore) -> None:
    older = await store.create(new_run(0))
    newer = await store.create(new_run(5))
    claimed = await store.claim_next(NOW)
    assert claimed is not None
    assert claimed.id == older.id
    assert claimed.status is RunStatus.RUNNING
    assert claimed.started_at == NOW
    second = await store.claim_next(NOW)
    assert second is not None
    assert second.id == newer.id
    assert await store.claim_next(NOW) is None


async def test_events_get_increasing_per_run_sequence_numbers(store: RunStore) -> None:
    a = await store.create(new_run())
    b = await store.create(new_run(1))
    for label in ("one", "two", "three"):
        await store.append_event(
            a.id, kind=EventKind.STATUS, source=EventSource.SYSTEM, payload={"t": label}, at=NOW
        )
    other = await store.append_event(
        b.id, kind=EventKind.COMMENTARY, source=EventSource.MODEL, payload={}, at=NOW
    )
    assert other.seq == 2  # create already wrote seq 1 ('queued')
    assert [e.seq for e in await store.events_after(a.id)] == [1, 2, 3, 4]
    assert [e.payload.get("t") for e in await store.events_after(a.id, after_seq=2)] == [
        "two",
        "three",
    ]
    assert await store.events_after(a.id, after_seq=4) == []
    assert len(await store.events_after(a.id, limit=2)) == 2


async def test_create_records_queued_as_the_first_event_before_any_claim(store: RunStore) -> None:
    created = await store.create(new_run())
    claimed = await store.claim_next(NOW)  # a worker claims straight away
    assert claimed is not None
    running = await store.append_event(
        created.id,
        kind=EventKind.STATUS,
        source=EventSource.SYSTEM,
        payload={"status": "running"},
        at=NOW,
    )
    events = await store.events_after(created.id)
    assert [(e.seq, e.payload["status"]) for e in events] == [(1, "queued"), (2, "running")]
    assert running.seq == 2


async def _running(store: RunStore) -> UUID:
    run = await store.create(new_run())
    claimed = await store.claim_next(NOW)
    assert claimed is not None
    return run.id


async def test_finish_moves_an_active_run_to_a_terminal_status_once(store: RunStore) -> None:
    run_id = await _running(store)
    done = NOW + timedelta(seconds=3)
    assert await store.finish(run_id, status=RunStatus.SUCCEEDED, now=done, usage={"n": 1})
    record = await store.get(run_id)
    assert record is not None
    assert record.status is RunStatus.SUCCEEDED
    assert record.finished_at == done
    assert record.usage == {"n": 1}
    assert not await store.finish(run_id, status=RunStatus.FAILED, now=done)


async def test_finish_refuses_runs_that_never_started_and_non_terminal_targets(
    store: RunStore,
) -> None:
    queued = await store.create(new_run())
    assert not await store.finish(queued.id, status=RunStatus.SUCCEEDED, now=NOW)
    run_id = await _running(store)
    with pytest.raises(ValueError, match="terminal"):
        await store.finish(run_id, status=RunStatus.RUNNING, now=NOW)


async def test_failed_runs_keep_only_the_error_type(store: RunStore) -> None:
    run_id = await _running(store)
    assert await store.finish(run_id, status=RunStatus.FAILED, now=NOW, error_type="TimeoutError")
    record = await store.get(run_id)
    assert record is not None
    assert record.error_type == "TimeoutError"


async def test_cancelling_a_queued_run_is_immediate(store: RunStore) -> None:
    run = await store.create(new_run())
    cancelled = await store.request_cancel(run.id, NOW)
    assert cancelled is not None
    assert cancelled.status is RunStatus.CANCELLED
    assert cancelled.finished_at == NOW
    assert await store.claim_next(NOW) is None


async def test_cancelling_a_running_run_asks_the_worker_to_stop(store: RunStore) -> None:
    run_id = await _running(store)
    asked = await store.request_cancel(run_id, NOW)
    assert asked is not None
    assert asked.status is RunStatus.CANCELLING
    assert asked.cancel_requested is True
    assert await store.finish(run_id, status=RunStatus.CANCELLED, now=NOW)


async def test_cancelling_finished_or_unknown_runs_changes_nothing(store: RunStore) -> None:
    run_id = await _running(store)
    await store.finish(run_id, status=RunStatus.SUCCEEDED, now=NOW)
    unchanged = await store.request_cancel(run_id, NOW)
    assert unchanged is not None
    assert unchanged.status is RunStatus.SUCCEEDED
    assert await store.request_cancel(uuid4(), NOW) is None


async def test_cancel_all_stops_queued_and_running_runs_but_not_finished_ones(
    store: RunStore,
) -> None:
    # Claim order is oldest-first, so build oldest to newest: finished, running, queued.
    finished_id = await _running(store)
    await store.finish(finished_id, status=RunStatus.SUCCEEDED, now=NOW)
    await store.create(new_run(1))
    running = await store.claim_next(NOW)
    assert running is not None
    running_id = running.id
    queued = await store.create(new_run(2))

    assert await store.cancel_all(NOW) == 2

    stopping = await store.get(running_id)
    waiting = await store.get(queued.id)
    done = await store.get(finished_id)
    assert stopping is not None
    assert waiting is not None
    assert done is not None
    assert stopping.status is RunStatus.CANCELLING
    assert waiting.status is RunStatus.CANCELLED
    assert done.status is RunStatus.SUCCEEDED
    assert await store.cancel_all(NOW) == 0  # already stopping or stopped


async def test_routing_is_recorded_on_the_run(store: RunStore) -> None:
    run_id = await _running(store)
    await store.set_routing(run_id, provider="ollama", model="m", routing_reason="ollama_available")
    record = await store.get(run_id)
    assert record is not None
    assert (record.provider, record.model, record.routing_reason) == (
        "ollama",
        "m",
        "ollama_available",
    )


async def test_artifacts_are_listed_per_run_in_creation_order(store: RunStore) -> None:
    run = await store.create(new_run())
    other = await store.create(new_run(1))
    first = ArtifactRecord(
        id=uuid4(),
        run_id=run.id,
        relpath="a.md",
        sha256="a" * 64,
        media_type="text/markdown",
        size_bytes=1,
        created_at=NOW,
    )
    second = first.model_copy(
        update={"id": uuid4(), "relpath": "b.md", "created_at": NOW + timedelta(seconds=1)}
    )
    await store.add_artifact(second)
    await store.add_artifact(first)
    assert [a.relpath for a in await store.list_artifacts(run.id)] == ["a.md", "b.md"]
    assert await store.list_artifacts(other.id) == []
    assert await store.get_artifact(first.id) == first
    assert await store.get_artifact(uuid4()) is None


async def test_list_started_returns_only_running_and_cancelling_runs(store: RunStore) -> None:
    running = await store.create(new_run(0))
    assert await store.claim_next(NOW) is not None  # claims `running`, the oldest
    asking = await store.create(new_run(1))
    assert await store.claim_next(NOW) is not None  # claims `asking`
    await store.request_cancel(asking.id, NOW)
    queued = await store.create(new_run(2))

    started = {r.id: r.status for r in await store.list_started()}

    assert started == {running.id: RunStatus.RUNNING, asking.id: RunStatus.CANCELLING}
    assert queued.id not in started


async def test_only_one_worker_can_hold_the_lock_at_a_time(store: RunStore) -> None:
    release_first = await store.acquire_worker_lock()
    assert release_first is not None
    assert await store.acquire_worker_lock() is None

    await release_first()

    release_again = await store.acquire_worker_lock()
    assert release_again is not None
    await release_again()


async def test_the_worker_lock_reads_free_when_no_worker_holds_it(store: RunStore) -> None:
    assert await store.worker_lock_held() is False


async def test_the_worker_lock_reads_held_while_a_worker_has_it_and_free_after(
    store: RunStore,
) -> None:
    release = await store.acquire_worker_lock()
    assert release is not None

    held = await store.worker_lock_held()
    await release()
    free = await store.worker_lock_held()

    assert (held, free) == (True, False)


async def test_looking_at_the_worker_lock_never_takes_it_or_lets_it_go(store: RunStore) -> None:
    # A probe that took the lock and gave it back would let a starting worker lose the race and
    # exit; a probe that released a held lock would let a second worker in. Neither may happen.
    for _ in range(3):
        assert await store.worker_lock_held() is False
    release = await store.acquire_worker_lock()
    assert release is not None  # still free to take after the probes

    for _ in range(3):
        assert await store.worker_lock_held() is True
    assert await store.acquire_worker_lock() is None  # and still held after them

    await release()
    assert await store.worker_lock_held() is False
