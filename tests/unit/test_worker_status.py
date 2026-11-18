"""GET /status says whether a worker is running, and says "unknown" rather than guess.

Only the worker moves a run out of `queued`, so a queued run with no worker waits for ever. The
desktop and the web app use this field to say so instead of showing a pipeline that looks stuck.
"""

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from apps.api.runs import build_runs_router
from packages.runs.memory import InMemoryRunStore
from packages.runs.service import RunService
from packages.runtime.router import Selection, WorkerState, cache_worker_probe
from packages.skills.registry import SkillRegistry
from tests.fakes import FakeProvider, owner_access

TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
AUTH = {"Authorization": f"Bearer {TOKEN}"}
NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


class Ticker:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class Probe:
    """A stand-in for `store.worker_lock_held` that counts calls and can fail."""

    def __init__(self, held: bool = False) -> None:
        self.held = held
        self.calls = 0
        self.fail = False

    async def __call__(self) -> bool:
        self.calls += 1
        if self.fail:
            raise RuntimeError("detail that must never be logged")
        return self.held


# --- the cache ----------------------------------------------------------------------------------


async def test_a_held_lock_is_running_and_a_free_one_is_absent() -> None:
    probe, clock = Probe(held=True), Ticker()
    state = cache_worker_probe(probe, ttl_seconds=5, clock=clock)

    assert await state() == "running"
    probe.held = False
    clock.now += 6

    assert await state() == "absent"


async def test_an_answer_is_reused_for_the_ttl_and_refreshed_after_it() -> None:
    probe, clock = Probe(held=False), Ticker()
    state = cache_worker_probe(probe, ttl_seconds=5, clock=clock)

    first = await state()
    probe.held = True
    clock.now += 4.9
    within = await state()
    clock.now += 0.2
    after = await state()

    assert (first, within, after) == ("absent", "absent", "running")
    assert probe.calls == 2  # a polling GUI does not hit the database on every request


async def test_a_probe_that_fails_is_unknown_and_never_remembered() -> None:
    probe, clock = Probe(held=True), Ticker()
    state = cache_worker_probe(probe, ttl_seconds=5, clock=clock)
    probe.fail = True

    failed = await state()
    again = await state()  # no time has passed: a cached failure would still say unknown
    probe.fail = False
    recovered = await state()

    assert (failed, again, recovered) == ("unknown", "unknown", "running")
    assert probe.calls == 3


async def test_a_failing_probe_is_never_reported_as_absent() -> None:
    probe = Probe(held=False)
    probe.fail = True
    state = cache_worker_probe(probe, ttl_seconds=5, clock=Ticker())

    assert (
        await state() != "absent"
    )  # "absent" tells the owner to start a worker; unsure is not that


async def test_a_failing_probe_logs_only_the_exception_type(
    capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    probe = Probe()
    probe.fail = True

    await cache_worker_probe(probe, ttl_seconds=5, clock=Ticker())()

    out, err = capsys.readouterr()
    assert "detail that must never be logged" not in out + err + caplog.text
    assert "RuntimeError" in out + err + caplog.text


# --- the route ----------------------------------------------------------------------------------


def build_app(
    tmp_path: Path, store: InMemoryRunStore, worker_state: object | None = None
) -> FastAPI:
    registry = SkillRegistry()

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
    extra = {} if worker_state is None else {"worker_state": worker_state}
    router = build_runs_router(
        access=owner_access(),
        service=service,
        store=store,
        registry=registry,
        artifact_root=tmp_path / "artifacts",
        select_provider=select,
        poll_seconds=0.01,
        **extra,  # type: ignore[arg-type]
    )
    app = FastAPI()
    app.include_router(router)
    return app


async def status(app: FastAPI) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get("/status", headers=AUTH)


@pytest.fixture
def store() -> InMemoryRunStore:
    return InMemoryRunStore()


async def test_status_says_absent_when_no_worker_holds_the_lock(
    tmp_path: Path, store: InMemoryRunStore
) -> None:
    response = await status(build_app(tmp_path, store))

    assert response.status_code == 200
    assert response.json()["worker"] == "absent"


async def test_status_says_running_while_a_worker_holds_the_lock(
    tmp_path: Path, store: InMemoryRunStore
) -> None:
    release = await store.acquire_worker_lock()
    assert release is not None

    response = await status(build_app(tmp_path, store))

    assert response.json()["worker"] == "running"
    await release()


async def test_status_keeps_the_provider_fields_and_adds_only_the_worker(
    tmp_path: Path, store: InMemoryRunStore
) -> None:
    body = (await status(build_app(tmp_path, store))).json()

    assert set(body) == {"provider", "is_model", "reason", "worker"}
    assert body["reason"] == "test_selection"


async def test_a_store_that_cannot_answer_is_unknown_not_a_500_and_not_absent(
    tmp_path: Path, store: InMemoryRunStore
) -> None:
    async def broken() -> WorkerState:
        raise RuntimeError("database detail")

    response = await status(build_app(tmp_path, store, worker_state=broken))

    assert response.status_code == 200
    assert response.json()["worker"] == "unknown"
    assert "database detail" not in response.text


async def test_status_reuses_the_worker_answer_for_a_few_seconds(
    tmp_path: Path, store: InMemoryRunStore
) -> None:
    app = build_app(tmp_path, store)
    first = (await status(app)).json()["worker"]
    release = await store.acquire_worker_lock()  # a worker starts right after
    assert release is not None

    second = (await status(app)).json()["worker"]

    assert (first, second) == ("absent", "absent")  # cached, so polling stays cheap
    await release()


async def test_status_without_credentials_is_still_401(
    tmp_path: Path, store: InMemoryRunStore
) -> None:
    transport = httpx.ASGITransport(app=build_app(tmp_path, store))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/status")).status_code == 401
