"""Sub-agents: a skill may start specialist skills as child runs, inline and one level deep."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from packages.runs.memory import InMemoryRunStore
from packages.runs.models import EventKind, NewRun, RunRecord, RunStatus
from packages.runs.service import MAX_CHILDREN_PER_RUN, RunService
from packages.runtime.nomodel import NoModelProvider
from packages.runtime.router import Selection
from packages.skills.manifest import SkillManifest
from packages.skills.registry import ChildRunFailed, SkillContext, SkillRegistry, SpawnDeniedError
from packages.tools.registry import RiskTier

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

Handler = Callable[[BaseModel, SkillContext], Awaitable[BaseModel]]


class Empty(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Out(BaseModel):
    note: str = ""


def manifest(
    skill_id: str,
    *,
    spawns: tuple[str, ...] = (),
    approval: bool = False,
    timeout: int = 5,
) -> SkillManifest:
    return SkillManifest(
        id=skill_id,
        version="1.0.0",
        description="d",
        input_model=Empty,
        output_model=Out,
        risk_tier=RiskTier.READ,
        approval_required=approval,
        timeout_seconds=timeout,
        spawns=spawns,
    )


async def done(args: BaseModel, ctx: SkillContext) -> BaseModel:
    return Out(note="done")


def build(
    tmp_path: Path,
    parent: Handler,
    *,
    child: Handler = done,
    spawns: tuple[str, ...] = ("child",),
    child_spawns: tuple[str, ...] = (),
    child_approval: bool = False,
    timeout: int = 5,
    store: InMemoryRunStore | None = None,
) -> tuple[RunService, InMemoryRunStore]:
    registry = SkillRegistry()
    registry.register(manifest("parent", spawns=spawns, timeout=timeout), parent)
    registry.register(manifest("child", spawns=child_spawns, approval=child_approval), child)
    store = store or InMemoryRunStore()

    async def select() -> Selection:
        return Selection(NoModelProvider(), "test")

    service = RunService(
        store=store,
        registry=registry,
        roots=(tmp_path,),
        artifact_root=tmp_path / "artifacts",
        clock=lambda: NOW,
        select_provider=select,
        poll_seconds=0.01,
    )
    return service, store


async def run_parent(service: RunService, store: InMemoryRunStore) -> RunRecord:
    started = await service.start("parent", {}, requested_by="owner")
    claimed = await store.claim_next(NOW)
    assert claimed is not None
    assert claimed.id == started.id
    await service.execute(claimed)
    finished = await store.get(started.id)
    assert finished is not None
    return finished


async def children_of(store: InMemoryRunStore, parent: RunRecord) -> list[RunRecord]:
    return [r for r in await store.list_recent() if r.parent_run_id == parent.id]


async def error_reason(store: InMemoryRunStore, run: RunRecord) -> str | None:
    for event in await store.events_after(run.id):
        if event.kind is EventKind.ERROR:
            return str(event.payload["reason"])
    return None


async def test_a_skill_runs_a_specialist_as_a_child_run(tmp_path: Path) -> None:
    seen: list[BaseModel] = []

    async def parent(args: BaseModel, ctx: SkillContext) -> BaseModel:
        seen.append(await ctx.spawn("child", {}))
        return Out(note="parent")

    service, store = build(tmp_path, parent)
    run = await run_parent(service, store)

    assert run.status is RunStatus.SUCCEEDED
    assert seen == [Out(note="done")]
    [child] = await children_of(store, run)
    assert child.status is RunStatus.SUCCEEDED
    assert child.skill_id == "child"
    assert child.requested_by == f"run:{run.id}"
    child_events = [e.payload.get("status") for e in await store.events_after(child.id)]
    assert child_events[:2] == ["queued", "running"]
    assert child_events[-1] == "succeeded"
    parent_status = [
        e.payload for e in await store.events_after(run.id) if e.kind is EventKind.STATUS
    ]
    assert {"status": "child_started", "child_run_id": str(child.id), "skill_id": "child"} in (
        parent_status
    )
    assert {
        "status": "child_finished",
        "child_run_id": str(child.id),
        "child_status": "succeeded",
    } in parent_status


async def test_a_skill_cannot_spawn_what_its_manifest_does_not_name(tmp_path: Path) -> None:
    async def parent(args: BaseModel, ctx: SkillContext) -> BaseModel:
        return await ctx.spawn("child", {})

    service, store = build(tmp_path, parent, spawns=())
    run = await run_parent(service, store)
    assert run.status is RunStatus.FAILED
    assert await error_reason(store, run) == "spawn_denied"
    assert await children_of(store, run) == []


async def test_an_unknown_child_skill_is_denied(tmp_path: Path) -> None:
    async def parent(args: BaseModel, ctx: SkillContext) -> BaseModel:
        return await ctx.spawn("ghost", {})

    service, store = build(tmp_path, parent, spawns=("ghost",))
    run = await run_parent(service, store)
    assert run.status is RunStatus.FAILED
    assert await error_reason(store, run) == "spawn_denied"
    assert await children_of(store, run) == []


async def test_bad_child_input_is_refused_before_a_child_run_exists(tmp_path: Path) -> None:
    async def parent(args: BaseModel, ctx: SkillContext) -> BaseModel:
        return await ctx.spawn("child", {"unexpected": 1})

    service, store = build(tmp_path, parent)
    run = await run_parent(service, store)
    assert run.status is RunStatus.FAILED
    assert await error_reason(store, run) == "invalid_input"
    assert await children_of(store, run) == []


async def test_a_child_needing_approval_is_refused(tmp_path: Path) -> None:
    async def parent(args: BaseModel, ctx: SkillContext) -> BaseModel:
        return await ctx.spawn("child", {})

    service, store = build(tmp_path, parent, child_approval=True)
    run = await run_parent(service, store)
    assert await error_reason(store, run) == "spawn_denied"
    assert await children_of(store, run) == []


async def test_children_cannot_have_children(tmp_path: Path) -> None:
    async def parent(args: BaseModel, ctx: SkillContext) -> BaseModel:
        return await ctx.spawn("child", {})

    async def child(args: BaseModel, ctx: SkillContext) -> BaseModel:
        return await ctx.spawn("child", {})  # even though its manifest names itself

    service, store = build(tmp_path, parent, child=child, child_spawns=("child",))
    run = await run_parent(service, store)
    [kid] = await children_of(store, run)
    assert kid.status is RunStatus.FAILED
    assert await error_reason(store, kid) == "spawn_denied"
    assert run.status is RunStatus.FAILED
    assert await error_reason(store, run) == "child_failed"
    assert len(await store.list_recent()) == 2  # no grandchild


async def test_a_parent_may_start_only_so_many_children(tmp_path: Path) -> None:
    async def parent(args: BaseModel, ctx: SkillContext) -> BaseModel:
        for _ in range(MAX_CHILDREN_PER_RUN + 1):
            await ctx.spawn("child", {})
        return Out()

    service, store = build(tmp_path, parent)
    run = await run_parent(service, store)
    assert run.status is RunStatus.FAILED
    assert await error_reason(store, run) == "spawn_denied"
    kids = await children_of(store, run)
    assert len(kids) == MAX_CHILDREN_PER_RUN
    assert {k.status for k in kids} == {RunStatus.SUCCEEDED}


async def test_the_child_limit_holds_when_a_skill_spawns_concurrently(tmp_path: Path) -> None:
    """All the checks pass before any child is stored unless the slot is reserved up front."""

    async def parent(args: BaseModel, ctx: SkillContext) -> BaseModel:
        results = await asyncio.gather(
            *(ctx.spawn("child", {}) for _ in range(MAX_CHILDREN_PER_RUN + 3)),
            return_exceptions=True,
        )
        denied = [r for r in results if isinstance(r, SpawnDeniedError)]
        assert len(denied) == 3
        return Out()

    class YieldingStore(InMemoryRunStore):
        """Like Postgres, a write gives other tasks a turn before it lands."""

        async def create(self, run: NewRun) -> RunRecord:
            await asyncio.sleep(0)
            return await super().create(run)

    service, store = build(tmp_path, parent, store=YieldingStore())
    run = await run_parent(service, store)
    assert run.status is RunStatus.SUCCEEDED
    assert len(await children_of(store, run)) == MAX_CHILDREN_PER_RUN


async def test_a_failed_child_fails_the_parent_unless_it_handles_it(tmp_path: Path) -> None:
    async def broken(args: BaseModel, ctx: SkillContext) -> BaseModel:
        raise RuntimeError("secret detail")

    async def strict(args: BaseModel, ctx: SkillContext) -> BaseModel:
        return await ctx.spawn("child", {})

    service, store = build(tmp_path, strict, child=broken)
    run = await run_parent(service, store)
    assert run.status is RunStatus.FAILED
    assert run.error_type == "ChildRunFailed"
    assert await error_reason(store, run) == "child_failed"
    [kid] = await children_of(store, run)
    assert kid.status is RunStatus.FAILED
    assert kid.error_type == "RuntimeError"

    async def forgiving(args: BaseModel, ctx: SkillContext) -> BaseModel:
        try:
            return await ctx.spawn("child", {})
        except ChildRunFailed:
            return Out(note="degraded")

    service, store = build(tmp_path, forgiving, child=broken)
    run = await run_parent(service, store)
    assert run.status is RunStatus.SUCCEEDED


async def test_cancelling_a_parent_cancels_its_running_child(tmp_path: Path) -> None:
    entered = asyncio.Event()

    async def hang(args: BaseModel, ctx: SkillContext) -> BaseModel:
        entered.set()
        await asyncio.Event().wait()
        return Out()

    async def parent(args: BaseModel, ctx: SkillContext) -> BaseModel:
        return await ctx.spawn("child", {})

    service, store = build(tmp_path, parent, child=hang)
    started = await service.start("parent", {}, requested_by="owner")
    claimed = await store.claim_next(NOW)
    assert claimed is not None
    task = asyncio.create_task(service.execute(claimed))
    await asyncio.wait_for(entered.wait(), 2)
    await store.request_cancel(started.id, NOW)
    await asyncio.wait_for(task, 5)

    parent_run = await store.get(started.id)
    assert parent_run is not None
    assert parent_run.status is RunStatus.CANCELLED
    [kid] = await children_of(store, parent_run)
    assert kid.status is RunStatus.CANCELLED  # not left running until a worker restart
    assert kid.finished_at is not None


async def test_a_parent_that_times_out_does_not_leave_its_child_running(tmp_path: Path) -> None:
    entered = asyncio.Event()

    async def hang(args: BaseModel, ctx: SkillContext) -> BaseModel:
        entered.set()
        await asyncio.Event().wait()
        return Out()

    async def parent(args: BaseModel, ctx: SkillContext) -> BaseModel:
        return await ctx.spawn("child", {})

    service, store = build(tmp_path, parent, child=hang, timeout=1)
    run = await run_parent(service, store)
    assert run.status is RunStatus.FAILED
    assert await error_reason(store, run) == "timeout"
    [kid] = await children_of(store, run)
    assert kid.status is RunStatus.CANCELLED


async def test_cancelling_only_the_child_fails_the_parent_cleanly(tmp_path: Path) -> None:
    entered = asyncio.Event()

    async def hang(args: BaseModel, ctx: SkillContext) -> BaseModel:
        entered.set()
        await asyncio.Event().wait()
        return Out()

    async def parent(args: BaseModel, ctx: SkillContext) -> BaseModel:
        return await ctx.spawn("child", {})

    service, store = build(tmp_path, parent, child=hang)
    started = await service.start("parent", {}, requested_by="owner")
    claimed = await store.claim_next(NOW)
    assert claimed is not None
    task = asyncio.create_task(service.execute(claimed))
    await asyncio.wait_for(entered.wait(), 2)
    [kid] = [r for r in await store.list_recent() if r.parent_run_id == started.id]
    await store.request_cancel(kid.id, NOW)
    await asyncio.wait_for(task, 5)

    final_kid = await store.get(kid.id)
    assert final_kid is not None
    assert final_kid.status is RunStatus.CANCELLED
    final_parent = await store.get(started.id)
    assert final_parent is not None
    assert final_parent.status is RunStatus.FAILED
    assert await error_reason(store, final_parent) == "child_failed"


async def test_skills_without_a_spawn_hook_cannot_spawn(tmp_path: Path) -> None:
    """A context built by hand (as older tests do) has no way to start children."""
    from packages.skills.registry import SpawnDeniedError

    async def never(*_: object) -> BaseModel:
        raise AssertionError("not reached")

    context = SkillContext(roots=(tmp_path,), provider=NoModelProvider(), on_text=never)  # type: ignore[arg-type]
    try:
        await context.spawn("child", {})
    except SpawnDeniedError:
        return
    raise AssertionError("spawn should be denied by default")


def test_naming_spawn_targets_changes_the_manifest_hash() -> None:
    assert manifest("p").manifest_hash != manifest("p", spawns=("child",)).manifest_hash
    assert manifest("p", spawns=("a",)).manifest_hash != manifest("p", spawns=("b",)).manifest_hash
