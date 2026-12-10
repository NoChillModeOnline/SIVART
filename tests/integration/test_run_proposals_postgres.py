"""The run_proposals trigger and grants, as the application role. Needs `make services-up`."""

import itertools
from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from packages.policy.db import APP_ROLE
from packages.runs.proposals import TRANSITIONS, ProposalStatus

pytestmark = pytest.mark.integration

PAIRS = [(a.value, b.value) for a, b in TRANSITIONS]
ILLEGAL = [
    (a.value, b.value)
    for a, b in itertools.product(ProposalStatus, ProposalStatus)
    if a is not b and (a, b) not in TRANSITIONS
]


@pytest.fixture
async def owner(migrated_database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(migrated_database_url)
    yield engine
    await engine.dispose()


@pytest.fixture
async def app(migrated_database_url: str, owner: AsyncEngine) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(
        migrated_database_url, connect_args={"server_settings": {"role": APP_ROLE}}
    )
    yield engine
    await engine.dispose()


async def _run(engine: AsyncEngine) -> UUID:
    run_id = uuid4()
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO runs (id, skill_id, skill_version, manifest_hash, input, "
                "requested_by, status, created_at) VALUES (:id, 's', '1', 'h', '{}', 'owner', "
                "'queued', now())"
            ),
            {"id": run_id},
        )
    return run_id


async def _approval(engine: AsyncEngine) -> UUID:
    request_id = uuid4()
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO approvals (id, tool, fingerprint, idempotency_key, "
                "arguments_redacted, requested_by, status, created_at, expires_at) VALUES "
                "(:id, 'obsidian.write', 'f', :key, '{}', 'run', 'pending', now(), now())"
            ),
            {"id": request_id, "key": uuid4().hex},
        )
    return request_id


async def _proposal(engine: AsyncEngine, status: str = "held") -> UUID:
    run_id = await _run(engine)
    proposal_id = uuid4()
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO run_proposals (id, run_id, root_run_id, tool, fingerprint, "
                "idempotency_key, arguments_redacted, status, created_at, expires_at, "
                "sealed_arguments) VALUES (:id, :run, :run, 'obsidian.write', 'f', :key, '{}', "
                ":status, now(), now() + interval '7 days', 'ciphertext')"
            ),
            {"id": proposal_id, "run": run_id, "key": uuid4().hex, "status": status},
        )
    return proposal_id


async def _walk_to(owner: AsyncEngine, status: str) -> UUID:
    """A proposal in `status`, walked there by the table owner through legal pairs."""
    proposal_id = await _proposal(owner)
    path = {
        "held": [],
        "proposed": ["proposed"],
        "approved": ["proposed", "approved"],
        "rejected": ["proposed", "rejected"],
        "withdrawn": ["withdrawn"],
        "expired": ["expired"],
    }[status]
    for step in path:
        request = await _approval(owner) if step == "approved" else None
        async with owner.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE run_proposals SET status = :status, "
                    "approval_request_id = COALESCE(:request, approval_request_id) WHERE id = :id"
                ),
                {"status": step, "request": request, "id": proposal_id},
            )
    return proposal_id


async def _set(engine: AsyncEngine, proposal_id: UUID, status: str) -> None:
    request = await _approval(engine) if status == "approved" else None
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE run_proposals SET status = :status, decided_at = now(), "
                "approval_request_id = COALESCE(:request, approval_request_id) WHERE id = :id"
            ),
            {"status": status, "request": request, "id": proposal_id},
        )


async def _sealed(engine: AsyncEngine, proposal_id: UUID) -> str | None:
    async with engine.connect() as connection:
        value = await connection.execute(
            text("SELECT sealed_arguments FROM run_proposals WHERE id = :id"), {"id": proposal_id}
        )
        return value.scalar_one()


@pytest.mark.parametrize(("source", "target"), sorted(PAIRS))
async def test_every_transition_the_code_makes_is_allowed(
    owner: AsyncEngine, app: AsyncEngine, source: str, target: str
) -> None:
    proposal_id = await _walk_to(owner, source)

    await _set(app, proposal_id, target)

    open_target = target in {"held", "proposed"}
    assert (await _sealed(app, proposal_id) is not None) is open_target


@pytest.mark.parametrize(("source", "target"), sorted(ILLEGAL))
async def test_every_other_transition_is_refused(
    owner: AsyncEngine, app: AsyncEngine, source: str, target: str
) -> None:
    proposal_id = await _walk_to(owner, source)

    with pytest.raises(DBAPIError, match=r"illegal proposal transition|approval_request_id"):
        await _set(app, proposal_id, target)


@pytest.mark.parametrize("status", ["proposed", "approved", "rejected", "withdrawn", "expired"])
async def test_proposals_are_created_held(app: AsyncEngine, status: str) -> None:
    with pytest.raises(DBAPIError, match="created held"):
        await _proposal(app, status)


async def test_the_approval_request_is_set_once_and_only_on_approval(
    owner: AsyncEngine, app: AsyncEngine
) -> None:
    proposed = await _walk_to(owner, "proposed")
    request = await _approval(owner)
    with pytest.raises(DBAPIError, match="approval_request_id"):
        async with app.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE run_proposals SET status = 'rejected', approval_request_id = :r "
                    "WHERE id = :id"
                ),
                {"r": request, "id": proposed},
            )

    approved = await _walk_to(owner, "approved")
    with pytest.raises(DBAPIError, match=r"approval_request_id|illegal proposal transition"):
        async with app.begin() as connection:
            await connection.execute(
                text("UPDATE run_proposals SET approval_request_id = :r WHERE id = :id"),
                {"r": request, "id": approved},
            )


async def test_a_closed_proposal_cannot_be_rewritten_in_place(
    owner: AsyncEngine, app: AsyncEngine
) -> None:
    rejected = await _walk_to(owner, "rejected")

    with pytest.raises(DBAPIError, match="illegal proposal transition"):
        async with app.begin() as connection:
            await connection.execute(
                text("UPDATE run_proposals SET decided_at = now() WHERE id = :id"),
                {"id": rejected},
            )
