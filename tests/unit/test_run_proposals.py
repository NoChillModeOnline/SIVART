"""Proposals: a run may park approval-gated tool calls for the owner, nothing else (ADR 0009)."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from pydantic import BaseModel, ConfigDict

from packages.policy.crypto import ArgumentCipher
from packages.runs import proposals
from packages.runs.memory import InMemoryProposalStore, InMemoryRunStore
from packages.runs.models import EventKind, RunRecord, RunStatus
from packages.runs.proposals import (
    TRANSITIONS,
    Proposal,
    ProposalError,
    ProposalSink,
    ProposalStatus,
    derive_proposal_key,
)
from packages.runs.service import MAX_PROPOSALS_PER_RUN, RunService
from packages.runtime.nomodel import NoModelProvider
from packages.runtime.router import Selection
from packages.skills.manifest import SkillManifest
from packages.skills.registry import (
    ChildRunFailed,
    ProposalRef,
    ProposalUnavailableError,
    ProposeDeniedError,
    SkillContext,
    SkillRegistry,
)
from packages.tools.obsidian import OBSIDIAN_READ, OBSIDIAN_WRITE
from packages.tools.registry import RiskTier, ToolRegistry

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
WRITE = "obsidian.write"
NOTE = {"path": "Status.md", "content": "hello", "mode": "create"}

Handler = Callable[[BaseModel, SkillContext], Awaitable[BaseModel]]


class Empty(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Out(BaseModel):
    note: str = ""


def cipher() -> ArgumentCipher:
    return ArgumentCipher(Fernet.generate_key().decode())


def sink(
    store: InMemoryProposalStore,
    *,
    tools: tuple[Any, ...] = (OBSIDIAN_WRITE, OBSIDIAN_READ),
    with_cipher: bool = True,
) -> ProposalSink:
    return ProposalSink(
        store=store,
        registry=ToolRegistry(list(tools)),
        cipher=cipher() if with_cipher else None,
        clock=lambda: NOW,
    )


def manifest(
    skill_id: str,
    *,
    proposes: tuple[str, ...] = (),
    spawns: tuple[str, ...] = (),
    timeout: int = 5,
) -> SkillManifest:
    return SkillManifest(
        id=skill_id,
        version="1.0.0",
        description="d",
        input_model=Empty,
        output_model=Out,
        risk_tier=RiskTier.READ,
        approval_required=False,
        timeout_seconds=timeout,
        proposes=proposes,
        spawns=spawns,
    )


async def propose_note(args: BaseModel, ctx: SkillContext) -> BaseModel:
    ref = await ctx.propose(WRITE, dict(NOTE))
    return Out(note=str(ref.id))


def build(
    tmp_path: Path,
    parent: Handler,
    *,
    child: Handler = propose_note,
    parent_proposes: tuple[str, ...] = (WRITE,),
    child_proposes: tuple[str, ...] = (WRITE,),
    proposal_sink: ProposalSink | None = None,
    store: InMemoryProposalStore | None = None,
    timeout: int = 5,
) -> tuple[RunService, InMemoryRunStore, InMemoryProposalStore]:
    registry = SkillRegistry()
    registry.register(
        manifest("parent", proposes=parent_proposes, spawns=("child",), timeout=timeout), parent
    )
    registry.register(manifest("child", proposes=child_proposes), child)
    runs = InMemoryRunStore()
    store = store or InMemoryProposalStore()

    async def select() -> Selection:
        return Selection(NoModelProvider(), "test")

    service = RunService(
        store=runs,
        registry=registry,
        roots=(tmp_path,),
        artifact_root=tmp_path / "artifacts",
        clock=lambda: NOW,
        select_provider=select,
        poll_seconds=0.01,
        proposals=proposal_sink if proposal_sink is not None else sink(store),
    )
    return service, runs, store


async def run_parent(service: RunService, runs: InMemoryRunStore) -> RunRecord:
    started = await service.start("parent", {}, requested_by="owner")
    claimed = await runs.claim_next(NOW)
    assert claimed is not None
    await service.execute(claimed)
    finished = await runs.get(started.id)
    assert finished is not None
    return finished


async def error_reason(runs: InMemoryRunStore, run: RunRecord) -> str | None:
    for event in await runs.events_after(run.id):
        if event.kind is EventKind.ERROR:
            return str(event.payload["reason"])
    return None


async def statuses(runs: InMemoryRunStore, run: RunRecord) -> list[dict[str, Any]]:
    return [e.payload for e in await runs.events_after(run.id) if e.kind is EventKind.STATUS]


async def only(store: InMemoryProposalStore) -> Proposal:
    [proposal] = await store.list_proposals()
    return proposal


# --- the state machine -------------------------------------------------------------------------


def a_proposal(status: ProposalStatus = ProposalStatus.PROPOSED) -> Proposal:
    return Proposal(
        id=uuid4(),
        run_id=uuid4(),
        root_run_id=uuid4(),
        tool=WRITE,
        fingerprint="f",
        idempotency_key="run:k",
        arguments_redacted={},
        status=status,
        created_at=NOW,
        expires_at=NOW + timedelta(days=7),
        sealed_arguments="sealed",
    )


def test_approve_binds_the_request_and_drops_the_ciphertext() -> None:
    request_id = uuid4()
    approved = proposals.approve(a_proposal(), request_id=request_id, now=NOW)

    assert approved.status is ProposalStatus.APPROVED
    assert approved.approval_request_id == request_id
    assert approved.decided_at == NOW
    assert approved.sealed_arguments is None


def test_reject_drops_the_ciphertext() -> None:
    rejected = proposals.reject(a_proposal(), now=NOW)

    assert rejected.status is ProposalStatus.REJECTED
    assert rejected.sealed_arguments is None
    assert rejected.approval_request_id is None


@pytest.mark.parametrize("status", [s for s in ProposalStatus if s is not ProposalStatus.PROPOSED])
def test_only_a_proposed_proposal_can_be_decided(status: ProposalStatus) -> None:
    with pytest.raises(ProposalError) as approve_error:
        proposals.approve(a_proposal(status), request_id=uuid4(), now=NOW)
    with pytest.raises(ProposalError) as reject_error:
        proposals.reject(a_proposal(status), now=NOW)

    assert approve_error.value.code == reject_error.value.code == "not_proposed"


def test_a_lapsed_proposal_cannot_be_decided_and_expires() -> None:
    later = NOW + timedelta(days=8)
    with pytest.raises(ProposalError) as error:
        proposals.approve(a_proposal(), request_id=uuid4(), now=later)

    assert error.value.code == "expired"
    expired = proposals.expire_if_due(a_proposal(), later)
    assert expired.status is ProposalStatus.EXPIRED
    assert expired.sealed_arguments is None
    assert proposals.expire_if_due(a_proposal(), NOW).status is ProposalStatus.PROPOSED


def test_closed_proposals_never_expire_again() -> None:
    closed = a_proposal(ProposalStatus.REJECTED)
    assert proposals.expire_if_due(closed, NOW + timedelta(days=30)) is closed


def test_naive_times_are_refused() -> None:
    with pytest.raises(ValueError, match="timezone"):
        proposals.expire_if_due(a_proposal(), datetime(2026, 1, 1))


def test_the_sealed_arguments_never_serialize() -> None:
    proposal = a_proposal()

    assert "sealed_arguments" not in proposal.model_dump()
    assert "sealed" not in proposal.model_dump_json()
    assert "sealed" not in repr(proposal)


def test_the_key_is_derived_in_code_and_fits_the_handler_pattern() -> None:
    run_id = uuid4()
    key = derive_proposal_key(run_id, WRITE, "fp")

    assert key == derive_proposal_key(run_id, WRITE, "fp")
    assert key != derive_proposal_key(uuid4(), WRITE, "fp")
    assert key != derive_proposal_key(run_id, WRITE, "other")
    assert key.startswith("run:")
    assert len(key) <= 128


def test_every_pair_leaves_from_an_open_status() -> None:
    assert {src for src, _ in TRANSITIONS} <= proposals.OPEN_STATUSES


# --- the sink ----------------------------------------------------------------------------------


async def test_the_sink_parks_a_held_proposal_with_sealed_arguments() -> None:
    store = InMemoryProposalStore()
    run_id = uuid4()
    proposal = await sink(store).park(run_id=run_id, root_run_id=run_id, tool=WRITE, arguments=NOTE)

    assert proposal.status is ProposalStatus.HELD
    assert proposal.idempotency_key.startswith("run:")
    assert proposal.sealed_arguments is not None
    assert "hello" not in proposal.sealed_arguments
    assert proposal.arguments_redacted == {**NOTE}
    assert proposal.expires_at == NOW + proposals.DEFAULT_PROPOSAL_TTL
    assert await store.get(proposal.id) == proposal


async def test_the_same_call_in_one_run_is_one_proposal() -> None:
    store = InMemoryProposalStore()
    the_sink, run_id = sink(store), uuid4()
    first = await the_sink.park(run_id=run_id, root_run_id=run_id, tool=WRITE, arguments=NOTE)
    again = await the_sink.park(run_id=run_id, root_run_id=run_id, tool=WRITE, arguments=NOTE)

    assert again.id == first.id
    assert len(await store.list_proposals()) == 1


async def test_a_read_tool_is_never_a_proposal() -> None:
    store = InMemoryProposalStore()
    with pytest.raises(ProposeDeniedError):
        await sink(store).park(
            run_id=uuid4(), root_run_id=uuid4(), tool="obsidian.read", arguments={"path": "a.md"}
        )
    assert await store.list_proposals() == []


@pytest.mark.parametrize(
    "arguments",
    [
        {"path": "a.md"},  # missing content
        {**NOTE, "idempotency_key": "chosen-by-the-model"},  # no extra fields, no model keys
        {**NOTE, "mode": "overwrite"},
    ],
)
async def test_invalid_arguments_are_denied(arguments: dict[str, Any]) -> None:
    store = InMemoryProposalStore()
    with pytest.raises(ProposeDeniedError):
        await sink(store).park(run_id=uuid4(), root_run_id=uuid4(), tool=WRITE, arguments=arguments)
    assert await store.list_proposals() == []


async def test_a_tool_that_is_not_configured_is_unavailable() -> None:
    store = InMemoryProposalStore()
    with pytest.raises(ProposalUnavailableError) as error:
        await sink(store, tools=()).park(
            run_id=uuid4(), root_run_id=uuid4(), tool=WRITE, arguments=NOTE
        )
    assert error.value.reason == "tool_unavailable"


async def test_without_the_encryption_key_nothing_is_stored() -> None:
    store = InMemoryProposalStore()
    with pytest.raises(ProposalUnavailableError) as error:
        await sink(store, with_cipher=False).park(
            run_id=uuid4(), root_run_id=uuid4(), tool=WRITE, arguments=NOTE
        )
    assert error.value.reason == "arguments_unavailable"
    assert await store.list_proposals() == []


async def test_secret_looking_fields_are_redacted_for_the_owner() -> None:
    from packages.tools.registry import ToolSpec

    class Args(BaseModel):
        model_config = ConfigDict(extra="forbid")
        to: str
        token: str

    spec = ToolSpec(
        name="email.send", description="d", risk_tier=RiskTier.EXTERNAL_EFFECT, args_model=Args
    )
    store = InMemoryProposalStore()
    proposal = await sink(store, tools=(spec,)).park(
        run_id=uuid4(),
        root_run_id=uuid4(),
        tool="email.send",
        arguments={"to": "a@b.c", "token": "hunter2"},  # pragma: allowlist secret
    )

    assert "hunter2" not in proposal.model_dump_json()
    assert proposal.hidden_fields == ("token",)


# --- runs --------------------------------------------------------------------------------------


async def test_a_successful_run_shows_its_proposal_to_the_owner(tmp_path: Path) -> None:
    service, runs, store = build(tmp_path, propose_note)
    run = await run_parent(service, runs)

    assert run.status is RunStatus.SUCCEEDED
    proposal = await only(store)
    assert proposal.status is ProposalStatus.PROPOSED
    assert proposal.run_id == proposal.root_run_id == run.id
    events = await statuses(runs, run)
    assert {"status": "proposal_held", "proposal_id": str(proposal.id), "tool": WRITE} in events
    assert {"status": "proposals_released", "count": 1} in events
    # Released before the run turns succeeded, so the owner never sees success without it.
    names = [e.get("status") for e in events]
    assert names.index("proposals_released") < names.index("succeeded")


async def test_a_proposal_reference_carries_no_arguments(tmp_path: Path) -> None:
    refs: list[ProposalRef] = []

    async def parent(args: BaseModel, ctx: SkillContext) -> BaseModel:
        refs.append(await ctx.propose(WRITE, dict(NOTE)))
        return Out()

    service, runs, _ = build(tmp_path, parent)
    await run_parent(service, runs)

    assert set(refs[0].model_dump()) == {"id", "tool", "status"}
    assert refs[0].status == "held"


async def test_a_failed_run_withdraws_its_proposals(tmp_path: Path) -> None:
    async def parent(args: BaseModel, ctx: SkillContext) -> BaseModel:
        await ctx.propose(WRITE, dict(NOTE))
        raise RuntimeError("boom")

    service, runs, store = build(tmp_path, parent)
    run = await run_parent(service, runs)

    assert run.status is RunStatus.FAILED
    proposal = await only(store)
    assert proposal.status is ProposalStatus.WITHDRAWN
    assert proposal.sealed_arguments is None
    assert {"status": "proposals_withdrawn", "count": 1} in await statuses(runs, run)


async def test_a_timed_out_run_withdraws_its_proposals(tmp_path: Path) -> None:
    async def parent(args: BaseModel, ctx: SkillContext) -> BaseModel:
        await ctx.propose(WRITE, dict(NOTE))
        await asyncio.sleep(10)
        return Out()

    service, runs, store = build(tmp_path, parent, timeout=1)
    run = await run_parent(service, runs)

    assert run.status is RunStatus.FAILED
    assert (await only(store)).status is ProposalStatus.WITHDRAWN


async def test_a_cancelled_run_withdraws_its_proposals(tmp_path: Path) -> None:
    proposed = asyncio.Event()

    async def parent(args: BaseModel, ctx: SkillContext) -> BaseModel:
        await ctx.propose(WRITE, dict(NOTE))
        proposed.set()
        await asyncio.sleep(10)
        return Out()

    service, runs, store = build(tmp_path, parent)
    started = await service.start("parent", {}, requested_by="owner")
    claimed = await runs.claim_next(NOW)
    assert claimed is not None
    task = asyncio.create_task(service.execute(claimed))
    await proposed.wait()
    await runs.request_cancel(started.id, NOW)
    await task

    finished = await runs.get(started.id)
    assert finished is not None
    assert finished.status is RunStatus.CANCELLED
    assert (await only(store)).status is ProposalStatus.WITHDRAWN


async def test_a_childs_proposal_waits_for_the_parent(tmp_path: Path) -> None:
    async def parent(args: BaseModel, ctx: SkillContext) -> BaseModel:
        await ctx.spawn("child", {})
        return Out()

    service, runs, store = build(tmp_path, parent)
    run = await run_parent(service, runs)

    assert run.status is RunStatus.SUCCEEDED
    proposal = await only(store)
    assert proposal.status is ProposalStatus.PROPOSED
    assert proposal.root_run_id == run.id
    assert proposal.run_id != run.id
    [child] = [r for r in await runs.list_recent() if r.parent_run_id == run.id]
    assert proposal.run_id == child.id
    # The child's own success does not release anything: only the top-level run does.
    child_events = [e.get("status") for e in await statuses(runs, child)]
    assert "proposals_released" not in child_events


async def test_a_parent_that_fails_after_its_child_proposed_withdraws_it(tmp_path: Path) -> None:
    async def parent(args: BaseModel, ctx: SkillContext) -> BaseModel:
        await ctx.spawn("child", {})
        raise RuntimeError("boom")

    service, runs, store = build(tmp_path, parent)
    run = await run_parent(service, runs)

    assert run.status is RunStatus.FAILED
    assert (await only(store)).status is ProposalStatus.WITHDRAWN


async def test_a_failed_child_withdraws_its_proposal_and_the_parent_goes_on(
    tmp_path: Path,
) -> None:
    async def child(args: BaseModel, ctx: SkillContext) -> BaseModel:
        await ctx.propose(WRITE, dict(NOTE))
        raise RuntimeError("boom")

    async def parent(args: BaseModel, ctx: SkillContext) -> BaseModel:
        with pytest.raises(ChildRunFailed):
            await ctx.spawn("child", {})
        return Out()

    service, runs, store = build(tmp_path, parent, child=child)
    run = await run_parent(service, runs)

    assert run.status is RunStatus.SUCCEEDED
    assert (await only(store)).status is ProposalStatus.WITHDRAWN


async def test_a_tool_the_manifest_does_not_name_fails_the_run(tmp_path: Path) -> None:
    service, runs, store = build(tmp_path, propose_note, parent_proposes=())
    run = await run_parent(service, runs)

    assert run.status is RunStatus.FAILED
    assert await error_reason(runs, run) == "propose_denied"
    assert await store.list_proposals() == []


async def test_a_child_may_only_propose_what_its_own_manifest_names(tmp_path: Path) -> None:
    async def parent(args: BaseModel, ctx: SkillContext) -> BaseModel:
        with pytest.raises(ChildRunFailed):
            await ctx.spawn("child", {})
        return Out()

    service, runs, store = build(tmp_path, parent, child_proposes=())
    run = await run_parent(service, runs)

    assert run.status is RunStatus.SUCCEEDED
    [child] = [r for r in await runs.list_recent() if r.parent_run_id == run.id]
    assert await error_reason(runs, child) == "propose_denied"
    assert await store.list_proposals() == []


async def test_invalid_arguments_fail_the_run(tmp_path: Path) -> None:
    async def parent(args: BaseModel, ctx: SkillContext) -> BaseModel:
        await ctx.propose(WRITE, {"path": "a.md"})
        return Out()

    service, runs, store = build(tmp_path, parent)
    run = await run_parent(service, runs)

    assert await error_reason(runs, run) == "propose_denied"
    assert await store.list_proposals() == []


async def test_a_run_may_park_only_a_few_proposals(tmp_path: Path) -> None:
    async def parent(args: BaseModel, ctx: SkillContext) -> BaseModel:
        for i in range(MAX_PROPOSALS_PER_RUN + 1):
            await ctx.propose(WRITE, {**NOTE, "path": f"Note {i}.md"})
        return Out()

    service, runs, store = build(tmp_path, parent)
    run = await run_parent(service, runs)

    assert await error_reason(runs, run) == "propose_denied"
    found = await store.list_proposals()
    assert len(found) == MAX_PROPOSALS_PER_RUN
    assert {p.status for p in found} == {ProposalStatus.WITHDRAWN}


async def test_concurrent_proposals_cannot_pass_the_cap(tmp_path: Path) -> None:
    async def parent(args: BaseModel, ctx: SkillContext) -> BaseModel:
        calls = [
            ctx.propose(WRITE, {**NOTE, "path": f"Note {i}.md"})
            for i in range(MAX_PROPOSALS_PER_RUN + 2)
        ]
        await asyncio.gather(*calls, return_exceptions=True)
        return Out()

    service, runs, store = build(tmp_path, parent)
    await run_parent(service, runs)

    assert len(await store.list_proposals()) == MAX_PROPOSALS_PER_RUN


@pytest.mark.parametrize(
    ("proposal_sink", "reason"),
    [
        (None, "proposals_unavailable"),
        ("no_cipher", "arguments_unavailable"),
        ("no_tool", "tool_unavailable"),
    ],
)
async def test_a_skill_can_go_on_when_proposals_are_unavailable(
    tmp_path: Path, proposal_sink: str | None, reason: str
) -> None:
    seen: list[str] = []

    async def parent(args: BaseModel, ctx: SkillContext) -> BaseModel:
        try:
            await ctx.propose(WRITE, dict(NOTE))
        except ProposalUnavailableError as exc:
            seen.append(exc.reason)
        return Out()

    store = InMemoryProposalStore()
    chosen = {
        "no_cipher": sink(store, with_cipher=False),
        "no_tool": sink(store, tools=()),
    }.get(proposal_sink or "")
    registry = SkillRegistry()
    registry.register(manifest("parent", proposes=(WRITE,)), parent)
    runs = InMemoryRunStore()

    async def select() -> Selection:
        return Selection(NoModelProvider(), "test")

    service = RunService(
        store=runs,
        registry=registry,
        roots=(tmp_path,),
        artifact_root=tmp_path / "artifacts",
        clock=lambda: NOW,
        select_provider=select,
        poll_seconds=0.01,
        proposals=chosen,
    )
    run = await run_parent(service, runs)

    assert run.status is RunStatus.SUCCEEDED
    assert seen == [reason]
    assert await store.list_proposals() == []


async def test_without_a_sink_the_default_context_refuses_to_propose() -> None:
    ctx = SkillContext(roots=(), provider=NoModelProvider(), on_text=lambda _: asyncio.sleep(0))
    with pytest.raises(ProposeDeniedError):
        await ctx.propose(WRITE, dict(NOTE))


async def test_a_restarted_worker_withdraws_what_its_orphans_held(tmp_path: Path) -> None:
    service, runs, store = build(tmp_path, propose_note)
    started = await service.start("parent", {}, requested_by="owner")
    claimed = await runs.claim_next(NOW)
    assert claimed is not None
    the_sink = sink(store)
    await the_sink.park(run_id=claimed.id, root_run_id=claimed.id, tool=WRITE, arguments=NOTE)

    assert await service.recover_orphans() == 1
    assert (await only(store)).status is ProposalStatus.WITHDRAWN
    finished = await runs.get(started.id)
    assert finished is not None
    assert finished.status is RunStatus.FAILED


def test_proposes_is_part_of_the_manifest_hash_only_when_set() -> None:
    plain = manifest("x")
    proposing = manifest("x", proposes=(WRITE,))

    assert plain.manifest_hash != proposing.manifest_hash
    # A manifest that proposes nothing hashes as it did before `proposes` existed.
    assert "proposes" not in plain.model_dump(exclude_defaults=True)


def test_proposes_must_name_tools() -> None:
    with pytest.raises(ValueError, match="proposes"):
        manifest("x", proposes=("not a tool!",))
