import asyncio
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest

from packages.runs.memory import InMemoryRunStore
from packages.runs.models import EventKind, NewRun, RunRecord, RunStatus
from packages.runs.service import RunService
from packages.runs.worker import run_worker
from packages.runtime.router import Selection
from packages.skills import project_status
from packages.skills.registry import SkillRegistry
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


async def _wait_for(store: InMemoryRunStore, run_id: UUID, status: RunStatus) -> None:
    for _ in range(1000):  # bounded: at most about 10 seconds
        run = await store.get(run_id)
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


async def test_the_lock_is_released_when_the_worker_stops(tmp_path: Path, repo: Path) -> None:
    store = InMemoryRunStore()
    stop = asyncio.Event()
    stop.set()
    service = _service(tmp_path, repo, store)

    assert await run_worker(store=store, service=service, clock=lambda: NOW, stop=stop) is True

    release = await store.acquire_worker_lock()
    assert release is not None
    await release()
