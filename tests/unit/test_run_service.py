import asyncio
import hashlib
import json
import subprocess
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import BaseModel, ConfigDict

from packages.runs.memory import InMemoryRunStore
from packages.runs.models import EventKind, EventSource, RunRecord, RunStatus
from packages.runs.service import InvalidRunInputError, RunService, UnknownSkillError
from packages.runtime.nomodel import NoModelProvider
from packages.runtime.provider import ModelProvider
from packages.runtime.router import Selection
from packages.skills import project_status
from packages.skills.manifest import SkillManifest
from packages.skills.registry import SkillContext, SkillRegistry
from packages.tools.registry import RiskTier
from tests.fakes import FakeProvider

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
_GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]


class Empty(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Out(BaseModel):
    ok: bool = True


def _selector(provider: ModelProvider) -> Callable[[], Awaitable[Selection]]:
    async def select() -> Selection:
        return Selection(provider, "test_selection")

    return select


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    for args in (["init", "-b", "main"], ["commit", "--allow-empty", "-m", "first commit"]):
        subprocess.run([*_GIT, "-C", str(root), *args], check=True, capture_output=True)  # noqa: S603
    return root


def _service(
    tmp_path: Path,
    repo: Path,
    provider: ModelProvider,
    registry: SkillRegistry | None = None,
) -> tuple[RunService, InMemoryRunStore]:
    store = InMemoryRunStore()
    if registry is None:
        registry = SkillRegistry()
        project_status.register(registry)
    service = RunService(
        store=store,
        registry=registry,
        roots=(repo,),
        artifact_root=tmp_path / "artifacts",
        clock=lambda: NOW,
        select_provider=_selector(provider),
    )
    return service, store


async def _run_to_end(service: RunService, store: InMemoryRunStore) -> RunRecord:
    claimed = await store.claim_next(NOW)
    assert claimed is not None
    await service.execute(claimed)
    finished = await store.get(claimed.id)
    assert finished is not None
    return finished


def _custom_registry(
    handler: Callable[[BaseModel, SkillContext], Awaitable[BaseModel]], timeout: int = 5
) -> SkillRegistry:
    registry = SkillRegistry()
    manifest = SkillManifest(
        id="custom",
        version="1.0.0",
        description="d",
        input_model=Empty,
        output_model=Out,
        risk_tier=RiskTier.READ,
        approval_required=False,
        timeout_seconds=timeout,
    )
    registry.register(manifest, handler)
    return registry


async def test_start_validates_input_and_queues_a_pinned_run(tmp_path: Path, repo: Path) -> None:
    service, store = _service(tmp_path, repo, NoModelProvider())
    run = await service.start("project-status", {"root": str(repo)}, requested_by="owner")
    assert run.status is RunStatus.QUEUED
    assert run.manifest_hash == project_status.manifest.manifest_hash
    assert [e.payload["status"] for e in await store.events_after(run.id)] == ["queued"]


async def test_the_queued_event_is_sequence_one_even_if_a_worker_claims_at_once(
    tmp_path: Path, repo: Path
) -> None:
    service, store = _service(tmp_path, repo, NoModelProvider())
    run = await service.start("project-status", {"root": str(repo)}, requested_by="owner")
    events = await store.events_after(run.id)
    assert [(e.seq, e.payload["status"]) for e in events] == [(1, "queued")]
    claimed = await store.claim_next(NOW)
    assert claimed is not None
    await service.execute(claimed)
    statuses = [
        e.payload["status"] for e in await store.events_after(run.id) if e.kind is EventKind.STATUS
    ]
    assert statuses[:2] == ["queued", "running"]


async def test_start_rejects_unknown_skills_and_bad_input(tmp_path: Path, repo: Path) -> None:
    service, _ = _service(tmp_path, repo, NoModelProvider())
    with pytest.raises(UnknownSkillError):
        await service.start("nope", {}, requested_by="owner")
    with pytest.raises(InvalidRunInputError):
        await service.start("project-status", {"root": "x", "extra": 1}, requested_by="owner")
    with pytest.raises(InvalidRunInputError):
        await service.start("project-status", {}, requested_by="owner")


async def test_a_successful_run_streams_events_and_saves_hashed_artifacts(
    tmp_path: Path, repo: Path
) -> None:
    service, store = _service(tmp_path, repo, FakeProvider(["All ", "good."]))
    run = await service.start("project-status", {"root": str(repo)}, requested_by="owner")

    done = await _run_to_end(service, store)

    assert done.status is RunStatus.SUCCEEDED
    assert (done.provider, done.routing_reason) == ("fake", "test_selection")
    assert done.usage is not None
    assert done.usage["measured"] is True
    events = await store.events_after(run.id)
    statuses = [e.payload["status"] for e in events if e.kind is EventKind.STATUS]
    assert statuses == ["queued", "running", "routed", *["stage"] * 8, "succeeded"]
    commentary = [e for e in events if e.kind is EventKind.COMMENTARY]
    assert [e.payload["text"] for e in commentary] == ["All ", "good."] * 4  # one reply per stage
    assert all(e.source is EventSource.MODEL for e in commentary)
    assert all(e.source is EventSource.SYSTEM for e in events if e.kind is not EventKind.COMMENTARY)
    artifacts = await store.list_artifacts(run.id)
    assert sorted(a.relpath for a in artifacts) == [f"{run.id}/report.json", f"{run.id}/report.md"]
    for artifact in artifacts:
        data = (tmp_path / "artifacts" / artifact.relpath).read_bytes()
        assert hashlib.sha256(data).hexdigest() == artifact.sha256
        assert len(data) == artifact.size_bytes
    report = json.loads((tmp_path / "artifacts" / f"{run.id}/report.json").read_text("utf-8"))
    assert report["summary"] == "All good."


async def test_a_run_without_a_model_still_succeeds_and_says_so(tmp_path: Path, repo: Path) -> None:
    service, store = _service(tmp_path, repo, NoModelProvider())
    await service.start("project-status", {"root": str(repo)}, requested_by="owner")
    done = await _run_to_end(service, store)
    assert done.status is RunStatus.SUCCEEDED
    assert done.usage == {"measured": False, "note": "no model used"}


async def test_a_denied_path_fails_with_a_reason_code_and_never_echoes_the_path(
    tmp_path: Path, repo: Path
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    service, store = _service(tmp_path, repo, NoModelProvider())
    run = await service.start("project-status", {"root": str(outside)}, requested_by="owner")

    done = await _run_to_end(service, store)

    assert done.status is RunStatus.FAILED
    assert done.error_type == "PathDeniedError"
    events = await store.events_after(run.id)
    errors = [e for e in events if e.kind is EventKind.ERROR]
    assert [e.payload["reason"] for e in errors] == ["path_denied"]
    assert str(outside) not in json.dumps([e.payload for e in events])
    assert await store.list_artifacts(run.id) == []


async def test_unexpected_exceptions_are_recorded_by_type_only(tmp_path: Path, repo: Path) -> None:
    async def boom(args: BaseModel, ctx: SkillContext) -> BaseModel:
        raise RuntimeError("secret-token-123")

    service, store = _service(tmp_path, repo, NoModelProvider(), _custom_registry(boom))
    run = await service.start("custom", {}, requested_by="owner")

    done = await _run_to_end(service, store)

    assert done.status is RunStatus.FAILED
    assert done.error_type == "RuntimeError"
    events = await store.events_after(run.id)
    assert "secret-token-123" not in json.dumps([e.payload for e in events])
    assert [e.payload["reason"] for e in events if e.kind is EventKind.ERROR] == ["internal_error"]


async def test_a_run_that_exceeds_its_timeout_fails(tmp_path: Path, repo: Path) -> None:
    async def slow(args: BaseModel, ctx: SkillContext) -> BaseModel:
        await asyncio.sleep(30)
        return Out()

    service, store = _service(tmp_path, repo, NoModelProvider(), _custom_registry(slow, timeout=1))
    run = await service.start("custom", {}, requested_by="owner")

    done = await _run_to_end(service, store)

    assert done.status is RunStatus.FAILED
    events = await store.events_after(run.id)
    assert [e.payload["reason"] for e in events if e.kind is EventKind.ERROR] == ["timeout"]


async def test_cancelling_a_running_run_stops_it(tmp_path: Path, repo: Path) -> None:
    started = asyncio.Event()

    async def wait_forever(args: BaseModel, ctx: SkillContext) -> BaseModel:
        started.set()
        await asyncio.sleep(30)
        return Out()

    service, store = _service(tmp_path, repo, NoModelProvider(), _custom_registry(wait_forever))
    run = await service.start("custom", {}, requested_by="owner")
    claimed = await store.claim_next(NOW)
    assert claimed is not None

    worker = asyncio.create_task(service.execute(claimed))
    await asyncio.wait_for(started.wait(), timeout=5)
    await store.request_cancel(run.id, NOW)
    await asyncio.wait_for(worker, timeout=5)

    done = await store.get(run.id)
    assert done is not None
    assert done.status is RunStatus.CANCELLED
    statuses = [
        e.payload["status"] for e in await store.events_after(run.id) if e.kind is EventKind.STATUS
    ]
    assert statuses[-1] == "cancelled"


async def test_a_store_error_mid_run_cancels_the_skill_and_fails_the_run(
    tmp_path: Path, repo: Path
) -> None:
    started = asyncio.Event()
    stopped = asyncio.Event()

    async def wait_forever(args: BaseModel, ctx: SkillContext) -> BaseModel:
        started.set()
        try:
            await asyncio.sleep(30)
        finally:
            stopped.set()
        return Out()

    service, store = _service(tmp_path, repo, NoModelProvider(), _custom_registry(wait_forever))
    run = await service.start("custom", {}, requested_by="owner")
    claimed = await store.claim_next(NOW)
    assert claimed is not None
    real_get = store.get
    left = {"failures": 1}

    async def flaky_get(run_id: UUID) -> RunRecord | None:  # mirrors RunStore.get
        if started.is_set() and left["failures"]:
            left["failures"] -= 1
            raise ConnectionError("password=hunter2 database restarting")
        return await real_get(run_id)

    store.get = flaky_get  # type: ignore[method-assign]
    await asyncio.wait_for(service.execute(claimed), timeout=5)

    assert stopped.is_set()  # the skill task was cancelled, not left running
    done = await real_get(run.id)
    assert done is not None
    assert done.status is RunStatus.FAILED
    assert done.error_type == "ConnectionError"
    events = await store.events_after(run.id)
    assert [e.payload["reason"] for e in events if e.kind is EventKind.ERROR] == ["internal_error"]
    assert "hunter2" not in repr(events)


async def test_a_changed_manifest_refuses_to_run(tmp_path: Path, repo: Path) -> None:
    service, store = _service(tmp_path, repo, NoModelProvider())
    run = await service.start("project-status", {"root": str(repo)}, requested_by="owner")

    async def noop(args: BaseModel, ctx: SkillContext) -> BaseModel:
        return Out()

    # A redeploy between queue and run: same skill id, different declared permissions.
    redeployed = SkillRegistry()
    redeployed.register(project_status.manifest.model_copy(update={"version": "9.9.9"}), noop)
    after_redeploy = RunService(
        store=store,
        registry=redeployed,
        roots=(repo,),
        artifact_root=tmp_path / "artifacts",
        clock=lambda: NOW,
        select_provider=_selector(NoModelProvider()),
    )

    done = await _run_to_end(after_redeploy, store)

    assert done.status is RunStatus.FAILED
    events = await store.events_after(run.id)
    assert [e.payload["reason"] for e in events if e.kind is EventKind.ERROR] == [
        "manifest_changed"
    ]


async def test_stage_events_name_the_model_and_usage_is_summed(tmp_path: Path, repo: Path) -> None:
    service, store = _service(tmp_path, repo, FakeProvider(["ok"]))
    queued = await service.start("project-status", {"root": str(repo)}, requested_by="owner")

    done = await _run_to_end(service, store)

    events = await store.events_after(queued.id)
    stages = [e.payload for e in events if e.payload.get("status") == "stage"]
    assert [(p["stage"], p["state"]) for p in stages] == [
        (stage, state)
        for stage in ("SCANNER", "PLANNER", "WORKER", "AUDITOR")
        for state in ("running", "completed")
    ]
    assert all(p["model"] is None for p in stages)  # FakeProvider has no model name
    assert done.usage is not None
    assert done.usage["input_tokens"] == 4
    assert done.usage["output_tokens"] == 4
