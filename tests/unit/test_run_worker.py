import asyncio
import subprocess
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import BaseModel, ConfigDict

from packages.runs.memory import InMemoryRunStore
from packages.runs.models import EventKind, NewRun, RunRecord, RunStatus
from packages.runs.service import RunService
from packages.runs.worker import run_worker
from packages.runtime.router import Selection
from packages.skills import project_status
from packages.skills.manifest import SkillManifest
from packages.skills.registry import SkillContext, SkillRegistry
from packages.tools.registry import RiskTier
from tests.fakes import FakeProvider

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
_GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    for args in (["init", "-b", "main"], ["commit", "--allow-empty", "-m", "first commit"]):
        subprocess.run([*_GIT, "-C", str(root), *args], check=True, capture_output=True)  # noqa: S603
    return root


def _service(tmp_path: Path, repo: Path, store: InMemoryRunStore) -> RunService:
    registry = SkillRegistry()
    project_status.register(registry)

    async def select() -> Selection:
        return Selection(FakeProvider(["ok"]), "test_selection")

    return RunService(
        store=store,
        registry=registry,
        roots=(repo,),
        artifact_root=tmp_path / "artifacts",
        clock=lambda: NOW,
        select_provider=select,
    )


async def _wait_for(
    store: InMemoryRunStore,
    run_id: UUID,
    status: RunStatus,
    get: Callable[[UUID], Awaitable[RunRecord | None]] | None = None,
) -> None:
    for _ in range(1000):  # bounded: at most about 10 seconds
        run = await (get or store.get)(run_id)
        if run is not None and run.status is status:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"run never reached {status}")


async def test_the_worker_runs_queued_runs_oldest_first_then_idles(
    tmp_path: Path, repo: Path
) -> None:
    store = InMemoryRunStore()
    service = _service(tmp_path, repo, store)
    first = await service.start("project-status", {"root": str(repo)}, requested_by="owner")
    second = await service.start("project-status", {"root": str(repo)}, requested_by="owner")
    stop = asyncio.Event()

    worker = asyncio.create_task(
        run_worker(store=store, service=service, clock=lambda: NOW, stop=stop, poll_seconds=0.01)
    )
    await _wait_for(store, first.id, RunStatus.SUCCEEDED)
    await _wait_for(store, second.id, RunStatus.SUCCEEDED)
    stop.set()
    await asyncio.wait_for(worker, timeout=5)


async def test_the_worker_stops_promptly_when_idle(tmp_path: Path, repo: Path) -> None:
    store = InMemoryRunStore()
    stop = asyncio.Event()
    worker = asyncio.create_task(
        run_worker(
            store=store,
            service=_service(tmp_path, repo, store),
            clock=lambda: NOW,
            stop=stop,
            poll_seconds=30,
        )
    )
    await asyncio.sleep(0.05)
    stop.set()
    await asyncio.wait_for(worker, timeout=2)


async def test_a_store_error_does_not_kill_the_worker(tmp_path: Path, repo: Path) -> None:
    store = InMemoryRunStore()
    service = _service(tmp_path, repo, store)
    run = await service.start("project-status", {"root": str(repo)}, requested_by="owner")
    real_claim = store.claim_next
    failures = {"left": 2}

    async def flaky(now: datetime) -> RunRecord | None:  # mirrors RunStore.claim_next
        if failures["left"]:
            failures["left"] -= 1
            raise ConnectionError("database restarting")
        return await real_claim(now)

    store.claim_next = flaky  # type: ignore[method-assign]
    stop = asyncio.Event()
    worker = asyncio.create_task(
        run_worker(store=store, service=service, clock=lambda: NOW, stop=stop, poll_seconds=0.01)
    )
    await _wait_for(store, run.id, RunStatus.SUCCEEDED)
    stop.set()
    await asyncio.wait_for(worker, timeout=5)


async def test_a_restart_fails_runs_the_dead_worker_left_running(
    tmp_path: Path, repo: Path
) -> None:
    store = InMemoryRunStore()
    service = _service(tmp_path, repo, store)
    orphan = await service.start("project-status", {"root": str(repo)}, requested_by="owner")
    assert await store.claim_next(NOW) is not None  # a worker took it, then died
    waiting = await service.start("project-status", {"root": str(repo)}, requested_by="owner")

    assert await service.recover_orphans() == 1

    failed = await store.get(orphan.id)
    assert failed is not None
    assert failed.status is RunStatus.FAILED
    assert failed.error_type == "WorkerRestarted"
    events = await store.events_after(orphan.id)
    errors = [e.payload["reason"] for e in events if e.kind is EventKind.ERROR]
    assert errors == ["worker_restarted"]
    assert events[-1].payload == {"status": "failed"}
    untouched = await store.get(waiting.id)
    assert untouched is not None
    assert untouched.status is RunStatus.QUEUED
    assert await service.recover_orphans() == 0


async def test_the_worker_recovers_orphans_before_taking_new_work(
    tmp_path: Path, repo: Path
) -> None:
    store = InMemoryRunStore()
    service = _service(tmp_path, repo, store)
    orphan = await store.create(
        NewRun(
            id=UUID(int=1),
            skill_id="project-status",
            skill_version="1.0.0",
            manifest_hash="h",
            input={"root": str(repo)},
            requested_by="owner",
            created_at=NOW,
        )
    )
    await store.claim_next(NOW)
    stop = asyncio.Event()

    worker = asyncio.create_task(
        run_worker(store=store, service=service, clock=lambda: NOW, stop=stop, poll_seconds=0.01)
    )
    await _wait_for(store, orphan.id, RunStatus.FAILED)
    stop.set()
    await asyncio.wait_for(worker, timeout=5)


async def test_a_second_worker_refuses_to_start_and_leaves_running_runs_alone(
    tmp_path: Path, repo: Path
) -> None:
    store = InMemoryRunStore()
    service = _service(tmp_path, repo, store)
    held = await store.acquire_worker_lock()  # the first worker, in the middle of a run
    assert held is not None
    live = await service.start("project-status", {"root": str(repo)}, requested_by="owner")
    assert await store.claim_next(NOW) is not None

    started = await run_worker(
        store=store, service=service, clock=lambda: NOW, stop=asyncio.Event(), poll_seconds=0.01
    )

    assert started is False
    untouched = await store.get(live.id)
    assert untouched is not None
    assert untouched.status is RunStatus.RUNNING  # not failed as an "orphan"
    await held()


class _LockLost(InMemoryRunStore):
    """A store whose one-worker lock silently vanishes (a database restart drops the session)."""

    async def worker_lock_held(self) -> bool:
        return False


async def test_a_worker_whose_lock_was_lost_stops_instead_of_serving_on(
    tmp_path: Path, repo: Path
) -> None:
    store = _LockLost()
    service = _service(tmp_path, repo, store)

    started = await asyncio.wait_for(
        run_worker(
            store=store, service=service, clock=lambda: NOW, stop=asyncio.Event(), poll_seconds=0.01
        ),
        timeout=5,
    )

    assert started is True  # it did start; it then gave up the lock it no longer held


async def test_the_lock_is_released_when_the_worker_stops(tmp_path: Path, repo: Path) -> None:
    store = InMemoryRunStore()
    stop = asyncio.Event()
    stop.set()
    service = _service(tmp_path, repo, store)

    assert await run_worker(store=store, service=service, clock=lambda: NOW, stop=stop) is True

    release = await store.acquire_worker_lock()
    assert release is not None
    await release()


class _Empty(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Out(BaseModel):
    ok: bool = True


async def test_a_database_blip_mid_run_does_not_leave_the_run_stuck(
    tmp_path: Path, repo: Path
) -> None:
    store = InMemoryRunStore()
    started = asyncio.Event()
    stopped = asyncio.Event()

    async def block(args: BaseModel, ctx: SkillContext) -> BaseModel:
        started.set()
        try:
            await asyncio.sleep(30)
        finally:
            stopped.set()
        return _Out()

    registry = SkillRegistry()
    project_status.register(registry)
    registry.register(
        SkillManifest(
            id="blocker",
            version="1.0.0",
            description="d",
            input_model=_Empty,
            output_model=_Out,
            risk_tier=RiskTier.READ,
            approval_required=False,
            timeout_seconds=30,
        ),
        block,
    )

    async def select() -> Selection:
        return Selection(FakeProvider(["ok"]), "test_selection")

    service = RunService(
        store=store,
        registry=registry,
        roots=(repo,),
        artifact_root=tmp_path / "artifacts",
        clock=lambda: NOW,
        select_provider=select,
        poll_seconds=0.01,
    )
    cancelling = await service.start("blocker", {}, requested_by="owner")
    real_get, real_append = store.get, store.append_event
    outage = {"gets": 1, "appends": 1}  # the poll fails once, then so does the failure record

    async def flaky_get(run_id: UUID) -> RunRecord | None:  # mirrors RunStore.get
        if started.is_set() and outage["gets"]:
            outage["gets"] -= 1
            raise ConnectionError("database restarting")
        return await real_get(run_id)

    async def flaky_append(run_id: UUID, **kwargs: object) -> object:
        if started.is_set() and not outage["gets"] and outage["appends"]:
            outage["appends"] -= 1
            raise ConnectionError("database restarting")
        return await real_append(run_id, **kwargs)  # type: ignore[arg-type]

    store.get = flaky_get  # type: ignore[method-assign]
    store.append_event = flaky_append  # type: ignore[method-assign]
    stop = asyncio.Event()
    worker = asyncio.create_task(
        run_worker(store=store, service=service, clock=lambda: NOW, stop=stop, poll_seconds=0.01)
    )
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        await store.request_cancel(cancelling.id, NOW)  # a cancel racing the outage
        await _wait_for(store, cancelling.id, RunStatus.FAILED, real_get)

        assert stopped.is_set()
        failed = await real_get(cancelling.id)
        assert failed is not None
        assert failed.error_type == "WorkerRestarted"  # recovered by the idle worker, not stuck
        follow_up = await service.start("project-status", {"root": str(repo)}, requested_by="owner")
        await _wait_for(store, follow_up.id, RunStatus.SUCCEEDED, real_get)  # and it keeps serving
    finally:
        stop.set()
        await asyncio.wait_for(worker, timeout=5)
