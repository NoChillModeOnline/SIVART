"""/status tells a queued run's owner whether a worker is running, against real Postgres.

With no worker a started run stays `queued` for ever, so the field must say `absent`. When another
connection holds the one-worker lock (as a real worker does) it must say `running`, and looking must
never take the lock.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from apps.api.runs import build_runs_router
from packages.policy.db import APP_ROLE
from packages.runs.service import RunService
from packages.runs.sql import SqlRunStore
from packages.runtime.router import Selection, cache_worker_probe
from packages.skills import project_status
from packages.skills.registry import SkillRegistry
from tests.fakes import FakeProvider, owner_access

pytestmark = pytest.mark.integration

TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
AUTH = {"Authorization": f"Bearer {TOKEN}"}
NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


class Ticker:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
async def engines(migrated_database_url: str) -> AsyncIterator[tuple[AsyncEngine, AsyncEngine]]:
    """Two app-role engines: the API's, and a stand-in for the worker's own connection."""
    options = {"connect_args": {"server_settings": {"role": APP_ROLE}}}
    api, worker = (create_async_engine(migrated_database_url, **options) for _ in range(2))
    yield api, worker
    await api.dispose()
    await worker.dispose()


async def test_a_queued_run_with_no_worker_says_absent_and_a_held_lock_says_running(
    engines: tuple[AsyncEngine, AsyncEngine], tmp_path: Path
) -> None:
    api_engine, worker_engine = engines
    store, worker_store = SqlRunStore(api_engine), SqlRunStore(worker_engine)
    registry = SkillRegistry()
    project_status.register(registry)

    async def select() -> Selection:
        return Selection(FakeProvider(["ok"]), "test_selection")

    service = RunService(
        store=store,
        registry=registry,
        roots=(tmp_path,),
        artifact_root=tmp_path / "artifacts",
        clock=lambda: NOW,
        select_provider=select,
    )
    clock = Ticker()
    app = FastAPI()
    app.include_router(
        build_runs_router(
            access=owner_access(),
            service=service,
            store=store,
            registry=registry,
            artifact_root=tmp_path / "artifacts",
            select_provider=select,
            worker_state=cache_worker_probe(store.worker_lock_held, ttl_seconds=5, clock=clock),
        )
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        started = await client.post(
            "/runs",
            headers=AUTH,
            json={"skill_id": "project-status", "input": {"root": str(tmp_path)}},
        )
        waiting = (await client.get("/status", headers=AUTH)).json()["worker"]
        run = (await client.get(f"/runs/{started.json()['id']}", headers=AUTH)).json()

        release = await worker_store.acquire_worker_lock()  # a worker starts
        assert release is not None
        clock.now += 6  # past the cache
        running = (await client.get("/status", headers=AUTH)).json()["worker"]
        clock.now += 6
        still = (await client.get("/status", headers=AUTH)).json()["worker"]
        await release()
        clock.now += 6
        gone = (await client.get("/status", headers=AUTH)).json()["worker"]

    assert started.status_code == 202
    assert run["run"]["status"] == "queued"  # nothing claims it without a worker
    assert (waiting, running, still, gone) == ("absent", "running", "running", "absent")
    again = await worker_store.acquire_worker_lock()
    assert again is not None  # checking /status never took the lock
    await again()
