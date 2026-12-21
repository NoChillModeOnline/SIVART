"""Behaviour every ApprovalStore must share. The sql param needs `make services-up`."""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from packages.policy.approvals import (
    ApprovalRequest,
    ApprovalStatus,
    approve,
    consume,
    create_request,
    deny,
)
from packages.policy.db import APP_ROLE
from packages.policy.memory import InMemoryApprovalStore
from packages.policy.models import ApprovalStore
from packages.policy.sql import SqlApprovalStore
from packages.tools.calls import ToolCall, validate_call
from packages.tools.registry import ToolRegistry

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
TTL = timedelta(minutes=15)


@pytest.fixture(params=["memory", pytest.param("sql", marks=pytest.mark.integration)])
async def store(request: pytest.FixtureRequest) -> AsyncIterator[ApprovalStore]:
    if request.param == "memory":
        yield InMemoryApprovalStore()
        return
    url: str = request.getfixturevalue("migrated_database_url")
    owner = create_async_engine(url)
    async with owner.begin() as connection:
        await connection.execute(text("TRUNCATE approvals, run_proposals"))
    await owner.dispose()
    # The store itself runs as the least-privilege application role, as it does in production.
    engine = create_async_engine(url, connect_args={"server_settings": {"role": APP_ROLE}})
    yield SqlApprovalStore(engine)
    await engine.dispose()


async def test_expire_due_expires_only_open_requests_past_their_deadline(
    store: ApprovalStore, registry: ToolRegistry
) -> None:
    call = validate_call(registry, make_call(registry, "k-sealed"))
    sealed = create_request(call, requested_by="agent", now=NOW, ttl=TTL, sealed_arguments="x")
    approved = make_request(registry, "k-approved")
    fresh = create_request(
        validate_call(registry, make_call(registry, "k-fresh")),
        requested_by="agent",
        now=NOW + TTL,
        ttl=TTL,
    )
    for request in (sealed, approved, fresh):
        await store.add(request)
    await store.transition(
        approve(approved, approver="owner", now=NOW), expected=ApprovalStatus.PENDING
    )
    after_deadline = NOW + TTL + timedelta(seconds=1)

    assert await store.expire_due(NOW + TTL) == 0  # the deadline itself is not past
    assert await store.expire_due(after_deadline) == 2  # pending and approved both lapse

    lapsed = await store.get(sealed.id)
    assert lapsed is not None
    assert lapsed.status is ApprovalStatus.EXPIRED
    assert lapsed.sealed_arguments is None  # the ciphertext goes with the deadline
    still_open = await store.get(fresh.id)
    assert still_open is not None
    assert still_open.status is ApprovalStatus.PENDING
    assert await store.expire_due(after_deadline) == 0


def make_call(registry: ToolRegistry, key: str, subject: str = "hi") -> ToolCall:
    return ToolCall(
        tool="email.send",
        arguments={"to": "a@b.c", "subject": subject, "token": "hunter2"},
        idempotency_key=key,
    )


def make_request(
    registry: ToolRegistry, key: str | None = None, subject: str = "hi"
) -> ApprovalRequest:
    call = validate_call(registry, make_call(registry, key or uuid4().hex, subject))
    return create_request(call, requested_by="agent", now=NOW, ttl=TTL)


async def test_add_then_get_round_trips_every_field(
    store: ApprovalStore, registry: ToolRegistry
) -> None:
    request = make_request(registry)

    assert await store.add(request) is True

    assert await store.get(request.id) == request


async def test_get_unknown_id_returns_none(store: ApprovalStore) -> None:
    assert await store.get(uuid4()) is None


async def test_duplicate_idempotency_key_for_the_same_tool_is_refused(
    store: ApprovalStore, registry: ToolRegistry
) -> None:
    first = make_request(registry, key="same-key")
    second = make_request(registry, key="same-key", subject="different")
    await store.add(first)

    assert await store.add(second) is False

    assert await store.get(second.id) is None


async def test_find_by_idempotency_returns_the_stored_request(
    store: ApprovalStore, registry: ToolRegistry
) -> None:
    request = make_request(registry, key="find-me")
    await store.add(request)

    assert await store.find_by_idempotency("email.send", "find-me") == request
    assert await store.find_by_idempotency("email.send", "other") is None
    assert await store.find_by_idempotency("notes.create", "find-me") is None


@pytest.mark.parametrize("dead", [ApprovalStatus.EXPIRED, ApprovalStatus.FAILED])
async def test_an_expired_or_failed_request_frees_its_idempotency_key(
    store: ApprovalStore, registry: ToolRegistry, dead: ApprovalStatus
) -> None:
    first = make_request(registry, key="retry-me")
    await store.add(first)
    await move_to(store, registry, first, dead)
    second = create_request(
        validate_call(registry, make_call(registry, "retry-me")),
        requested_by="agent",
        now=NOW + timedelta(minutes=1),
        ttl=TTL,
    )

    assert await store.add(second) is True

    assert await store.find_by_idempotency("email.send", "retry-me") == second  # newest wins
    assert await store.get(first.id) is not None  # the spent request stays on record


@pytest.mark.parametrize(
    "live", [ApprovalStatus.PENDING, ApprovalStatus.APPROVED, ApprovalStatus.CONSUMED]
)
async def test_a_live_request_still_blocks_a_second_one_for_the_key(
    store: ApprovalStore, registry: ToolRegistry, live: ApprovalStatus
) -> None:
    first = make_request(registry, key="held")
    await store.add(first)
    await move_to(store, registry, first, live)

    assert await store.add(make_request(registry, key="held")) is False


async def move_to(
    store: ApprovalStore,
    registry: ToolRegistry,
    request: ApprovalRequest,
    target: ApprovalStatus,
) -> None:
    """Walk a stored pending request along legal transitions to `target`."""
    call = validate_call(registry, make_call(registry, request.idempotency_key))
    approved = approve(request, approver="travis", now=NOW)
    consumed = consume(approved, call, now=NOW)
    steps: dict[ApprovalStatus, list[tuple[ApprovalRequest, ApprovalStatus]]] = {
        ApprovalStatus.PENDING: [],
        ApprovalStatus.APPROVED: [(approved, ApprovalStatus.PENDING)],
        ApprovalStatus.CONSUMED: [
            (approved, ApprovalStatus.PENDING),
            (consumed, ApprovalStatus.APPROVED),
        ],
        ApprovalStatus.FAILED: [
            (approved, ApprovalStatus.PENDING),
            (consumed, ApprovalStatus.APPROVED),
            (
                consumed.model_copy(update={"status": ApprovalStatus.FAILED}),
                ApprovalStatus.CONSUMED,
            ),
        ],
        ApprovalStatus.EXPIRED: [
            (request.model_copy(update={"status": ApprovalStatus.EXPIRED}), ApprovalStatus.PENDING)
        ],
    }
    for updated, expected in steps[target]:
        assert await store.transition(updated, expected=expected) is True


async def test_find_by_idempotency_returns_the_newest_of_several(
    store: ApprovalStore, registry: ToolRegistry
) -> None:
    older = make_request(registry, key="many")
    await store.add(older)
    await move_to(store, registry, older, ApprovalStatus.EXPIRED)
    newer = create_request(
        validate_call(registry, make_call(registry, "many")),
        requested_by="agent",
        now=NOW + timedelta(minutes=5),
        ttl=TTL,
    )
    await store.add(newer)

    assert await store.find_by_idempotency("email.send", "many") == newer


async def test_an_approval_can_be_revoked_but_a_spent_one_cannot(
    store: ApprovalStore, registry: ToolRegistry
) -> None:
    request = make_request(registry)
    await store.add(request)
    approved = approve(request, approver="travis", now=NOW)
    await store.transition(approved, expected=ApprovalStatus.PENDING)
    revoked = deny(approved, approver="travis", now=NOW)

    assert await store.transition(revoked, expected=ApprovalStatus.APPROVED) is True
    assert await store.transition(revoked, expected=ApprovalStatus.APPROVED) is False
    stored = await store.get(request.id)
    assert stored is not None
    assert stored.status is ApprovalStatus.DENIED
    assert stored.sealed_arguments is None


async def test_transition_applies_only_from_the_expected_status(
    store: ApprovalStore, registry: ToolRegistry
) -> None:
    request = make_request(registry)
    await store.add(request)
    approved = approve(request, approver="travis", now=NOW + timedelta(minutes=1))

    assert await store.transition(approved, expected=ApprovalStatus.PENDING) is True

    stored = await store.get(request.id)
    assert stored is not None
    assert stored.status is ApprovalStatus.APPROVED
    assert stored.decided_by == "travis"


async def test_transition_is_refused_when_the_status_has_moved_on(
    store: ApprovalStore, registry: ToolRegistry
) -> None:
    request = make_request(registry)
    await store.add(request)
    approved = approve(request, approver="travis", now=NOW)
    await store.transition(approved, expected=ApprovalStatus.PENDING)

    assert await store.transition(approved, expected=ApprovalStatus.PENDING) is False


async def test_transition_of_an_unknown_request_is_refused(
    store: ApprovalStore, registry: ToolRegistry
) -> None:
    ghost = approve(make_request(registry), approver="travis", now=NOW)

    assert await store.transition(ghost, expected=ApprovalStatus.PENDING) is False


async def test_only_one_of_many_concurrent_consumers_wins(
    store: ApprovalStore, registry: ToolRegistry
) -> None:
    request = make_request(registry)
    call = validate_call(registry, make_call(registry, request.idempotency_key))
    await store.add(request)
    approved = approve(request, approver="travis", now=NOW)
    await store.transition(approved, expected=ApprovalStatus.PENDING)
    consumed = consume(approved, call, now=NOW)

    results = await asyncio.gather(
        *(store.transition(consumed, expected=ApprovalStatus.APPROVED) for _ in range(8))
    )

    assert results.count(True) == 1


async def test_stored_ciphertext_round_trips_and_is_cleared_by_a_terminal_transition(
    store: ApprovalStore, registry: ToolRegistry
) -> None:
    call = validate_call(registry, make_call(registry, uuid4().hex))
    request = create_request(
        call, requested_by="agent", now=NOW, ttl=TTL, sealed_arguments="ciphertext"
    )
    await store.add(request)
    kept = await store.get(request.id)
    approved = approve(request, approver="travis", now=NOW)
    await store.transition(approved, expected=ApprovalStatus.PENDING)
    still_kept = await store.get(request.id)

    await store.transition(consume(approved, call, now=NOW), expected=ApprovalStatus.APPROVED)

    spent = await store.get(request.id)
    assert kept is not None
    assert kept.sealed_arguments == "ciphertext"
    assert still_kept is not None
    assert still_kept.sealed_arguments == "ciphertext"
    assert spent is not None
    assert spent.sealed_arguments is None


def request_at(registry: ToolRegistry, minutes: int) -> ApprovalRequest:
    call = validate_call(registry, make_call(registry, uuid4().hex, subject=f"s{minutes}"))
    created = NOW + timedelta(minutes=minutes)
    return create_request(call, requested_by="agent", now=created, ttl=TTL)


async def test_list_returns_newest_first(store: ApprovalStore, registry: ToolRegistry) -> None:
    older, newer = request_at(registry, 0), request_at(registry, 5)
    await store.add(older)
    await store.add(newer)

    listed = await store.list_requests()

    assert [request.id for request in listed] == [newer.id, older.id]


async def test_list_filters_by_status(store: ApprovalStore, registry: ToolRegistry) -> None:
    pending, decided = request_at(registry, 0), request_at(registry, 1)
    await store.add(pending)
    await store.add(decided)
    approved = approve(decided, approver="travis", now=NOW + timedelta(minutes=2))
    await store.transition(approved, expected=ApprovalStatus.PENDING)

    listed = await store.list_requests(status=ApprovalStatus.PENDING)

    assert [request.id for request in listed] == [pending.id]


async def test_list_honours_the_limit(store: ApprovalStore, registry: ToolRegistry) -> None:
    for minutes in range(3):
        await store.add(request_at(registry, minutes))

    assert len(await store.list_requests(limit=2)) == 2
