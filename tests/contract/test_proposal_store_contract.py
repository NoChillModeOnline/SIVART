"""Behaviour every ProposalStore must share. The sql param needs `make services-up`."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from packages.policy.db import APP_ROLE
from packages.runs.memory import InMemoryProposalStore, InMemoryRunStore
from packages.runs.models import NewRun, RunStore
from packages.runs.proposals import Proposal, ProposalStatus, ProposalStore
from packages.runs.sql import SqlProposalStore, SqlRunStore

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
LATER = NOW + timedelta(days=8)


@dataclass
class Stores:
    proposals: ProposalStore
    runs: RunStore
    engine: AsyncEngine | None = None

    async def run(self, parent: UUID | None = None) -> UUID:
        created = await self.runs.create(
            NewRun(
                id=uuid4(),
                skill_id="status-note-drafter",
                skill_version="1.0.0",
                manifest_hash="h" * 64,
                input={"root": "x"},
                requested_by="owner",
                parent_run_id=parent,
                created_at=NOW,
            )
        )
        return created.id

    async def approval_request(self) -> UUID:
        """An approvals row for approval_request_id to point at (FK in SQL)."""
        request_id = uuid4()
        if self.engine is not None:
            async with self.engine.begin() as connection:
                await connection.execute(
                    text(
                        "INSERT INTO approvals (id, tool, fingerprint, idempotency_key, "
                        "arguments_redacted, requested_by, status, created_at, expires_at) "
                        "VALUES (:id, 'obsidian.write', 'f', :key, '{}'::jsonb, 'owner', "
                        "'pending', :now, :exp)"
                    ),
                    {"id": request_id, "key": str(request_id), "now": NOW, "exp": LATER},
                )
        return request_id


@pytest.fixture(params=["memory", pytest.param("sql", marks=pytest.mark.integration)])
async def stores(request: pytest.FixtureRequest) -> AsyncIterator[Stores]:
    if request.param == "memory":
        yield Stores(InMemoryProposalStore(), InMemoryRunStore())
        return
    url: str = request.getfixturevalue("migrated_database_url")
    owner = create_async_engine(url)
    async with owner.begin() as connection:
        await connection.execute(
            text("ALTER TABLE run_events DISABLE TRIGGER run_events_no_truncate")
        )
        await connection.execute(
            text("TRUNCATE run_proposals, approvals, runs, run_events, artifacts")
        )
        await connection.execute(
            text("ALTER TABLE run_events ENABLE TRIGGER run_events_no_truncate")
        )
    engine = create_async_engine(url, connect_args={"server_settings": {"role": APP_ROLE}})
    yield Stores(SqlProposalStore(engine), SqlRunStore(engine), owner)
    await engine.dispose()
    await owner.dispose()


def held(run_id: UUID, root_run_id: UUID, *, key: str | None = None) -> Proposal:
    return Proposal(
        id=uuid4(),
        run_id=run_id,
        root_run_id=root_run_id,
        tool="obsidian.write",
        fingerprint="f" * 64,
        idempotency_key=key or f"run:{uuid4().hex}",
        arguments_redacted={"path": "a.md"},
        hidden_fields=("token",),
        status=ProposalStatus.HELD,
        created_at=NOW,
        expires_at=NOW + timedelta(days=7),
        sealed_arguments="ciphertext",
    )


async def test_a_proposal_round_trips_with_its_ciphertext(stores: Stores) -> None:
    run_id = await stores.run()
    proposal = held(run_id, run_id)

    assert await stores.proposals.add(proposal)
    stored = await stores.proposals.get(proposal.id)

    assert stored == proposal
    assert stored is not None
    assert stored.sealed_arguments == "ciphertext"
    assert stored.hidden_fields == ("token",)


async def test_one_key_per_tool(stores: Stores) -> None:
    run_id = await stores.run()
    first = held(run_id, run_id, key="run:same")

    assert await stores.proposals.add(first)
    assert not await stores.proposals.add(held(run_id, run_id, key="run:same"))
    assert await stores.proposals.find_by_key("obsidian.write", "run:same") == first
    assert await stores.proposals.find_by_key("obsidian.write", "run:other") is None


async def test_release_shows_only_the_tree_of_that_root(stores: Stores) -> None:
    root = await stores.run()
    child = await stores.run(parent=root)
    other = await stores.run()
    mine, childs, theirs = held(root, root), held(child, root), held(other, other)
    for proposal in (mine, childs, theirs):
        await stores.proposals.add(proposal)

    assert await stores.proposals.release_held(root, NOW) == 2

    shown = await stores.proposals.list_proposals(status=ProposalStatus.PROPOSED)
    assert {p.id for p in shown} == {mine.id, childs.id}
    released = await stores.proposals.get(mine.id)
    assert released is not None
    assert released.sealed_arguments == "ciphertext"  # kept until decided
    assert released.decided_at is None


async def test_withdrawing_a_child_leaves_its_siblings(stores: Stores) -> None:
    root = await stores.run()
    child = await stores.run(parent=root)
    mine, childs = held(root, root), held(child, root)
    await stores.proposals.add(mine)
    await stores.proposals.add(childs)

    assert await stores.proposals.withdraw_held(child, NOW) == 1
    withdrawn = await stores.proposals.get(childs.id)
    kept = await stores.proposals.get(mine.id)

    assert withdrawn is not None
    assert withdrawn.status is ProposalStatus.WITHDRAWN
    assert withdrawn.sealed_arguments is None
    assert withdrawn.decided_at == NOW
    assert kept is not None
    assert kept.status is ProposalStatus.HELD


async def test_withdrawing_a_root_takes_its_whole_tree(stores: Stores) -> None:
    root = await stores.run()
    child = await stores.run(parent=root)
    await stores.proposals.add(held(root, root))
    await stores.proposals.add(held(child, root))

    assert await stores.proposals.withdraw_held(root, NOW) == 2
    assert await stores.proposals.release_held(root, NOW) == 0


async def test_released_proposals_are_never_withdrawn(stores: Stores) -> None:
    root = await stores.run()
    await stores.proposals.add(held(root, root))
    await stores.proposals.release_held(root, NOW)

    assert await stores.proposals.withdraw_held(root, NOW) == 0


async def test_transition_is_compare_and_set(stores: Stores) -> None:
    root = await stores.run()
    proposal = held(root, root)
    await stores.proposals.add(proposal)
    await stores.proposals.release_held(root, NOW)
    request_id = await stores.approval_request()
    current = await stores.proposals.get(proposal.id)
    assert current is not None
    approved = current.model_copy(
        update={
            "status": ProposalStatus.APPROVED,
            "decided_at": NOW,
            "approval_request_id": request_id,
        }
    )

    assert not await stores.proposals.transition(approved, expected=ProposalStatus.HELD)
    assert await stores.proposals.transition(approved, expected=ProposalStatus.PROPOSED)
    assert not await stores.proposals.transition(approved, expected=ProposalStatus.PROPOSED)

    stored = await stores.proposals.get(proposal.id)
    assert stored is not None
    assert stored.status is ProposalStatus.APPROVED
    assert stored.approval_request_id == request_id
    assert stored.sealed_arguments is None  # dropped on close, whatever the caller sent


async def test_expire_due_closes_open_proposals_past_their_lifetime(stores: Stores) -> None:
    root, other = await stores.run(), await stores.run()
    left_held, left_proposed = held(root, root), held(other, other)
    await stores.proposals.add(left_held)
    await stores.proposals.add(left_proposed)
    await stores.proposals.release_held(other, NOW)

    assert await stores.proposals.expire_due(NOW) == 0
    assert await stores.proposals.expire_due(LATER) == 2

    for proposal_id in (left_held.id, left_proposed.id):
        stored = await stores.proposals.get(proposal_id)
        assert stored is not None
        assert stored.status is ProposalStatus.EXPIRED
        assert stored.sealed_arguments is None


async def test_list_is_newest_first_and_limited(stores: Stores) -> None:
    root = await stores.run()
    proposals = [
        held(root, root).model_copy(update={"created_at": NOW + timedelta(minutes=i)})
        for i in range(3)
    ]
    for proposal in proposals:
        await stores.proposals.add(proposal)

    listed = await stores.proposals.list_proposals(limit=2)

    assert [p.id for p in listed] == [proposals[2].id, proposals[1].id]
