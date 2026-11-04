"""End-to-end properties of the only path that can authorize an action."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from packages.policy.approvals import ApprovalError, ApprovalRequest, ApprovalStatus
from packages.policy.engine import PolicyEngine
from packages.policy.gate import ActionGate, GateKind
from packages.policy.memory import InMemoryApprovalStore, InMemoryAuditLog
from packages.policy.models import AuditEvent
from packages.tools.calls import ToolCall
from packages.tools.registry import ToolRegistry

OWNER = "travis"
START = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

READ = ToolCall(tool="search.notes", arguments={"query": "q"})
NOTE = ToolCall(tool="notes.create", arguments={"title": "t"}, idempotency_key="n1")
EMAIL = ToolCall(
    tool="email.send", arguments={"to": "a@b.c", "subject": "hi"}, idempotency_key="e1"
)


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> None:
        self.now += delta


class FailingAudit:
    async def append(self, event: AuditEvent) -> None:
        raise RuntimeError("audit store down")


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def store() -> InMemoryApprovalStore:
    return InMemoryApprovalStore()


@pytest.fixture
def audit() -> InMemoryAuditLog:
    return InMemoryAuditLog()


@pytest.fixture
def gate(
    registry: ToolRegistry, clock: Clock, store: InMemoryApprovalStore, audit: InMemoryAuditLog
) -> ActionGate:
    return ActionGate(
        engine=PolicyEngine(registry, internal_write_allowlist=["notes.create"]),
        approvals=store,
        audit=audit,
        owner_id=OWNER,
        clock=clock,
        ttl=timedelta(minutes=15),
    )


async def pending_email(gate: ActionGate) -> ApprovalRequest:
    outcome = await gate.submit(EMAIL, requested_by="agent")
    assert outcome.request is not None
    return outcome.request


async def test_reads_and_allowlisted_writes_are_authorized_immediately(gate: ActionGate) -> None:
    read = await gate.submit(READ, requested_by="agent")
    note = await gate.submit(NOTE, requested_by="agent")

    assert read.kind is GateKind.AUTHORIZED
    assert read.action is not None
    assert read.action.via == "policy"
    assert note.kind is GateKind.AUTHORIZED


async def test_external_effects_wait_for_approval(gate: ActionGate) -> None:
    outcome = await gate.submit(EMAIL, requested_by="agent")

    assert outcome.kind is GateKind.PENDING
    assert outcome.action is None
    assert outcome.request is not None
    assert outcome.request.status is ApprovalStatus.PENDING


async def test_resubmitting_never_turns_pending_into_authorized(gate: ActionGate) -> None:
    await gate.submit(EMAIL, requested_by="agent")
    again = await gate.submit(EMAIL, requested_by="agent")

    assert again.kind is GateKind.PENDING
    assert again.action is None


async def test_resubmitting_returns_the_same_request_without_duplicates(
    gate: ActionGate, store: InMemoryApprovalStore
) -> None:
    first = await pending_email(gate)
    second = await pending_email(gate)

    assert first.id == second.id
    assert len(store.requests) == 1


async def test_reusing_an_idempotency_key_with_different_arguments_is_denied(
    gate: ActionGate,
) -> None:
    await gate.submit(EMAIL, requested_by="agent")
    conflicting = ToolCall(
        tool="email.send", arguments={"to": "x@y.z", "subject": "other"}, idempotency_key="e1"
    )

    outcome = await gate.submit(conflicting, requested_by="agent")

    assert (outcome.kind, outcome.reason) == (GateKind.DENIED, "idempotency_key_conflict")


async def test_denied_calls_leave_nothing_behind(
    gate: ActionGate, store: InMemoryApprovalStore
) -> None:
    call = ToolCall(tool="shell.run", arguments={"cmd": "rm -rf /"})

    outcome = await gate.submit(call, requested_by="agent")

    assert (outcome.kind, outcome.reason) == (GateKind.DENIED, "unknown_tool")
    assert store.requests == {}


async def test_full_approval_flow_authorizes_exactly_once(gate: ActionGate) -> None:
    request = await pending_email(gate)

    await gate.decide(request.id, approver=OWNER, approve=True)
    first = await gate.authorize_approved(request.id, EMAIL)
    second = await gate.authorize_approved(request.id, EMAIL)

    assert first.kind is GateKind.AUTHORIZED
    assert first.action is not None
    assert first.action.via == "approval"
    assert (second.kind, second.reason) == (GateKind.DENIED, "not_approved")


async def test_nothing_is_authorized_before_approval(gate: ActionGate) -> None:
    request = await pending_email(gate)

    outcome = await gate.authorize_approved(request.id, EMAIL)

    assert (outcome.kind, outcome.reason) == (GateKind.DENIED, "not_approved")


async def test_changed_arguments_cannot_ride_on_an_existing_approval(gate: ActionGate) -> None:
    request = await pending_email(gate)
    await gate.decide(request.id, approver=OWNER, approve=True)
    swapped = ToolCall(
        tool="email.send", arguments={"to": "evil@x.y", "subject": "hi"}, idempotency_key="e1"
    )

    outcome = await gate.authorize_approved(request.id, swapped)

    assert (outcome.kind, outcome.reason) == (GateKind.DENIED, "fingerprint_mismatch")


async def test_a_different_tool_cannot_ride_on_an_existing_approval(gate: ActionGate) -> None:
    request = await pending_email(gate)
    await gate.decide(request.id, approver=OWNER, approve=True)

    outcome = await gate.authorize_approved(request.id, NOTE)

    assert outcome.kind is GateKind.DENIED


async def test_approvals_expire(gate: ActionGate, clock: Clock) -> None:
    request = await pending_email(gate)
    await gate.decide(request.id, approver=OWNER, approve=True)
    clock.advance(timedelta(minutes=16))

    outcome = await gate.authorize_approved(request.id, EMAIL)

    assert (outcome.kind, outcome.reason) == (GateKind.DENIED, "expired")


async def test_stale_requests_cannot_be_approved(gate: ActionGate, clock: Clock) -> None:
    request = await pending_email(gate)
    clock.advance(timedelta(minutes=16))

    with pytest.raises(ApprovalError) as info:
        await gate.decide(request.id, approver=OWNER, approve=True)

    assert info.value.code == "expired"


async def test_only_the_owner_can_decide(gate: ActionGate, store: InMemoryApprovalStore) -> None:
    request = await pending_email(gate)

    with pytest.raises(ApprovalError) as info:
        await gate.decide(request.id, approver="mallory", approve=True)

    assert info.value.code == "not_owner"
    assert store.requests[request.id].status is ApprovalStatus.PENDING


async def test_denied_requests_never_authorize(gate: ActionGate) -> None:
    request = await pending_email(gate)
    await gate.decide(request.id, approver=OWNER, approve=False)

    outcome = await gate.authorize_approved(request.id, EMAIL)

    assert (outcome.kind, outcome.reason) == (GateKind.DENIED, "not_approved")


async def test_unknown_request_ids_are_denied(gate: ActionGate) -> None:
    outcome = await gate.authorize_approved(uuid4(), EMAIL)

    assert (outcome.kind, outcome.reason) == (GateKind.DENIED, "unknown_request")


async def test_audit_log_records_every_step_of_the_flow(
    gate: ActionGate, audit: InMemoryAuditLog
) -> None:
    request = await pending_email(gate)
    await gate.decide(request.id, approver=OWNER, approve=True)
    await gate.authorize_approved(request.id, EMAIL)

    assert [e.event_type for e in audit.events] == [
        "call_evaluated",
        "approval_requested",
        "approval_granted",
        "approval_consumed",
    ]
    assert {e.fingerprint for e in audit.events} == {request.fingerprint}


async def test_audit_log_records_denials_and_rejections(
    gate: ActionGate, audit: InMemoryAuditLog
) -> None:
    await gate.submit(ToolCall(tool="shell.run", arguments={}), requested_by="agent")
    request = await pending_email(gate)
    with pytest.raises(ApprovalError):
        await gate.decide(request.id, approver="mallory", approve=True)

    kinds = [(e.event_type, e.reason) for e in audit.events]
    assert ("call_evaluated", "unknown_tool") in kinds
    assert ("approval_rejected", "not_owner") in kinds


async def test_audit_events_never_contain_argument_values(
    gate: ActionGate, audit: InMemoryAuditLog
) -> None:
    secretive = ToolCall(
        tool="email.send",
        arguments={"to": "a@b.c", "subject": "s", "token": "hunter2"},
        idempotency_key="e9",
    )
    await gate.submit(secretive, requested_by="agent")

    assert "hunter2" not in repr(audit.events)


async def test_concurrent_callers_cannot_both_spend_one_approval(gate: ActionGate) -> None:
    request = await pending_email(gate)
    await gate.decide(request.id, approver=OWNER, approve=True)

    outcomes = await asyncio.gather(*(gate.authorize_approved(request.id, EMAIL) for _ in range(5)))

    assert [o.kind for o in outcomes].count(GateKind.AUTHORIZED) == 1
    assert [o.kind for o in outcomes].count(GateKind.DENIED) == 4


async def test_concurrent_identical_submissions_create_one_request(
    gate: ActionGate, store: InMemoryApprovalStore
) -> None:
    outcomes = await asyncio.gather(*(gate.submit(EMAIL, requested_by="agent") for _ in range(5)))

    assert len(store.requests) == 1
    assert {o.request.id for o in outcomes if o.request is not None} == set(store.requests)


async def test_replaying_an_executed_call_is_refused(gate: ActionGate) -> None:
    request = await pending_email(gate)
    await gate.decide(request.id, approver=OWNER, approve=True)
    await gate.authorize_approved(request.id, EMAIL)

    replay = await gate.submit(EMAIL, requested_by="agent")

    assert (replay.kind, replay.reason) == (GateKind.DENIED, "already_executed")


async def test_a_failed_run_stays_spent_but_is_not_reported_as_executed(
    gate: ActionGate,
) -> None:
    request = await pending_email(gate)
    await gate.decide(request.id, approver=OWNER, approve=True)
    await gate.authorize_approved(request.id, EMAIL)

    await gate.mark_failed(request.id)

    replay = await gate.submit(EMAIL, requested_by="agent")
    again = await gate.authorize_approved(request.id, EMAIL)
    assert replay.kind is GateKind.PENDING  # a fresh request, not the spent one
    assert replay.request is not None
    assert replay.request.id != request.id
    assert again.kind is GateKind.DENIED
    assert again.action is None


async def test_mark_failed_only_touches_a_spent_approval(
    gate: ActionGate, store: InMemoryApprovalStore
) -> None:
    request = await pending_email(gate)
    await gate.decide(request.id, approver=OWNER, approve=True)

    await gate.mark_failed(request.id)  # approved but never consumed: nothing ran
    await gate.mark_failed(uuid4())

    assert store.requests[request.id].status is ApprovalStatus.APPROVED


async def test_losing_a_decision_race_is_recorded_as_a_rejection(
    gate: ActionGate, audit: InMemoryAuditLog
) -> None:
    request = await pending_email(gate)

    results = await asyncio.gather(
        gate.decide(request.id, approver=OWNER, approve=True),
        gate.decide(request.id, approver=OWNER, approve=False),
        return_exceptions=True,
    )

    assert sum(isinstance(r, ApprovalError) for r in results) == 1
    kinds = [(e.event_type, e.reason) for e in audit.events if e.request_id == request.id]
    assert ("approval_rejected", "not_pending") in kinds
    decisions = [e for e in audit.events if e.event_type in ("approval_granted", "approval_denied")]
    assert len(decisions) == 1  # the loser never wrote a decision it did not make


async def test_resubmitting_a_denied_call_stays_denied(gate: ActionGate) -> None:
    request = await pending_email(gate)
    await gate.decide(request.id, approver=OWNER, approve=False)

    replay = await gate.submit(EMAIL, requested_by="agent")

    assert (replay.kind, replay.reason) == (GateKind.DENIED, "approval_denied")


async def test_resubmitting_after_expiry_never_revives_the_old_request(
    gate: ActionGate, clock: Clock
) -> None:
    old = await pending_email(gate)
    clock.advance(timedelta(minutes=16))

    stale = await gate.authorize_approved(old.id, EMAIL)

    assert (stale.kind, stale.reason) == (GateKind.DENIED, "not_approved")


async def test_authorization_cannot_swap_the_idempotency_key(gate: ActionGate) -> None:
    request = await pending_email(gate)
    await gate.decide(request.id, approver=OWNER, approve=True)
    swapped = ToolCall(tool="email.send", arguments=EMAIL.arguments, idempotency_key="other-key")

    outcome = await gate.authorize_approved(request.id, swapped)

    assert (outcome.kind, outcome.reason) == (GateKind.DENIED, "idempotency_key_mismatch")


async def test_authorized_action_carries_the_approved_idempotency_key(gate: ActionGate) -> None:
    request = await pending_email(gate)
    await gate.decide(request.id, approver=OWNER, approve=True)

    outcome = await gate.authorize_approved(request.id, EMAIL)

    assert outcome.action is not None
    assert outcome.action.call.idempotency_key == "e1"


async def test_audit_neutralizes_untrusted_strings(
    gate: ActionGate, audit: InMemoryAuditLog
) -> None:
    hostile = ToolCall(tool="evil\nFAKE-ENTRY \x1b[31m" + "x" * 500, arguments={})

    await gate.submit(hostile, requested_by="agent\r\nforged-actor")

    event = audit.events[0]
    assert event.tool is not None
    assert len(event.tool) <= 80
    assert all(char.isprintable() for char in event.tool + event.actor)


async def test_audit_scrubs_secrets_hidden_in_untrusted_strings(
    gate: ActionGate, audit: InMemoryAuditLog
) -> None:
    fake_key = "sk-abcdefghijklmnopqrstuvwx"  # pragma: allowlist secret

    await gate.submit(ToolCall(tool=fake_key, arguments={}), requested_by="agent")

    assert fake_key not in repr(audit.events)


async def test_gate_fails_closed_when_the_audit_log_is_down(
    registry: ToolRegistry, clock: Clock, store: InMemoryApprovalStore
) -> None:
    gate = ActionGate(
        engine=PolicyEngine(registry),
        approvals=store,
        audit=FailingAudit(),
        owner_id=OWNER,
        clock=clock,
    )

    with pytest.raises(RuntimeError, match="audit store down"):
        await gate.submit(READ, requested_by="agent")


async def test_the_owner_can_revoke_an_approval_before_it_runs(
    gate: ActionGate, store: InMemoryApprovalStore
) -> None:
    request = await pending_email(gate)
    await gate.decide(request.id, approver=OWNER, approve=True)

    revoked = await gate.decide(request.id, approver=OWNER, approve=False)

    assert revoked.status is ApprovalStatus.DENIED
    assert store.requests[request.id].sealed_arguments is None
    outcome = await gate.authorize_approved(request.id, EMAIL)
    assert (outcome.kind, outcome.reason) == (GateKind.DENIED, "not_approved")


async def test_a_denied_request_cannot_be_approved_afterwards(gate: ActionGate) -> None:
    request = await pending_email(gate)
    await gate.decide(request.id, approver=OWNER, approve=False)

    with pytest.raises(ApprovalError) as info:
        await gate.decide(request.id, approver=OWNER, approve=True)

    assert info.value.code == "not_pending"


async def test_a_spent_approval_cannot_be_revoked(
    gate: ActionGate, store: InMemoryApprovalStore
) -> None:
    request = await pending_email(gate)
    await gate.decide(request.id, approver=OWNER, approve=True)
    await gate.authorize_approved(request.id, EMAIL)

    with pytest.raises(ApprovalError) as info:
        await gate.decide(request.id, approver=OWNER, approve=False)

    assert info.value.code == "not_pending"
    assert store.requests[request.id].status is ApprovalStatus.CONSUMED


async def test_revoking_an_approval_races_safely_with_spending_it(
    gate: ActionGate, store: InMemoryApprovalStore
) -> None:
    request = await pending_email(gate)
    await gate.decide(request.id, approver=OWNER, approve=True)

    revoke, spend = await asyncio.gather(
        gate.decide(request.id, approver=OWNER, approve=False),
        gate.authorize_approved(request.id, EMAIL),
        return_exceptions=True,
    )

    revoked = not isinstance(revoke, BaseException)
    spent = not isinstance(spend, BaseException) and spend.action is not None
    assert spent != revoked  # exactly one wins
    expected = ApprovalStatus.DENIED if revoked else ApprovalStatus.CONSUMED
    assert store.requests[request.id].status is expected


async def test_a_lost_deny_race_writes_no_audit_row_for_the_loser(
    gate: ActionGate, audit: InMemoryAuditLog
) -> None:
    request = await pending_email(gate)

    await asyncio.gather(
        gate.decide(request.id, approver=OWNER, approve=False),
        gate.decide(request.id, approver=OWNER, approve=False),
        return_exceptions=True,
    )

    assert [e.event_type for e in audit.events].count("approval_denied") == 1


async def test_double_submit_audits_one_approval_request(
    gate: ActionGate, audit: InMemoryAuditLog
) -> None:
    await asyncio.gather(
        gate.submit(EMAIL, requested_by="agent"), gate.submit(EMAIL, requested_by="agent")
    )

    assert [e.event_type for e in audit.events].count("approval_requested") == 1


class FailingOn:
    """An audit log that raises `error` for one event type and records the rest."""

    def __init__(self, event_type: str, error: BaseException) -> None:
        self.event_type = event_type
        self.error = error
        self.events: list[AuditEvent] = []

    async def append(self, event: AuditEvent) -> None:
        if event.event_type == self.event_type:
            raise self.error
        self.events.append(event)


def gate_failing_on(
    registry: ToolRegistry,
    clock: Clock,
    store: InMemoryApprovalStore,
    event_type: str,
    error: BaseException,
) -> ActionGate:
    return ActionGate(
        engine=PolicyEngine(registry),
        approvals=store,
        audit=FailingOn(event_type, error),
        owner_id=OWNER,
        clock=clock,
    )


@pytest.mark.parametrize("error", [RuntimeError("audit store down"), asyncio.CancelledError()])
async def test_a_failed_audit_after_spending_marks_the_approval_failed(
    registry: ToolRegistry, clock: Clock, store: InMemoryApprovalStore, error: BaseException
) -> None:
    gate = gate_failing_on(registry, clock, store, "approval_consumed", error)
    request = await pending_email(gate)
    await gate.decide(request.id, approver=OWNER, approve=True)

    with pytest.raises(type(error)):
        await gate.authorize_approved(request.id, EMAIL)

    assert store.requests[request.id].status is ApprovalStatus.FAILED  # not stuck as CONSUMED


async def test_a_failed_audit_after_approving_revokes_the_approval(
    registry: ToolRegistry, clock: Clock, store: InMemoryApprovalStore
) -> None:
    gate = gate_failing_on(registry, clock, store, "approval_granted", RuntimeError("down"))
    request = await pending_email(gate)

    with pytest.raises(RuntimeError):
        await gate.decide(request.id, approver=OWNER, approve=True)

    assert store.requests[request.id].status is ApprovalStatus.DENIED  # no unaudited approval


async def test_a_failed_audit_after_requesting_expires_the_request(
    registry: ToolRegistry, clock: Clock, store: InMemoryApprovalStore
) -> None:
    gate = gate_failing_on(registry, clock, store, "approval_requested", RuntimeError("down"))

    with pytest.raises(RuntimeError):
        await gate.submit(EMAIL, requested_by="agent")

    assert [r.status for r in store.requests.values()] == [ApprovalStatus.EXPIRED]


async def test_an_expired_request_can_be_requested_again_the_same_day(
    gate: ActionGate, clock: Clock, store: InMemoryApprovalStore
) -> None:
    first = await pending_email(gate)
    clock.advance(timedelta(minutes=16))

    again = await gate.submit(EMAIL, requested_by="agent")

    assert again.kind is GateKind.PENDING
    assert again.request is not None
    assert again.request.id != first.id
    assert store.requests[first.id].status is ApprovalStatus.EXPIRED
    await gate.decide(again.request.id, approver=OWNER, approve=True)
    approved = await gate.authorize_approved(again.request.id, EMAIL)
    assert approved.kind is GateKind.AUTHORIZED


async def test_a_failed_request_can_be_requested_again_the_same_day(gate: ActionGate) -> None:
    request = await pending_email(gate)
    await gate.decide(request.id, approver=OWNER, approve=True)
    await gate.authorize_approved(request.id, EMAIL)
    await gate.mark_failed(request.id)

    again = await gate.submit(EMAIL, requested_by="agent")

    assert again.kind is GateKind.PENDING
    assert again.request is not None
    assert again.request.id != request.id


async def test_concurrent_retries_after_expiry_share_one_new_request(
    gate: ActionGate, clock: Clock, store: InMemoryApprovalStore
) -> None:
    await pending_email(gate)
    clock.advance(timedelta(minutes=16))

    first, second = await asyncio.gather(
        gate.submit(EMAIL, requested_by="agent"), gate.submit(EMAIL, requested_by="agent")
    )

    assert first.request is not None
    assert second.request is not None
    assert first.request.id == second.request.id
    assert len(store.requests) == 2


async def test_a_retry_with_other_arguments_after_expiry_still_conflicts(
    gate: ActionGate, clock: Clock
) -> None:
    await pending_email(gate)
    clock.advance(timedelta(minutes=16))
    other = ToolCall(
        tool="email.send", arguments={"to": "x@y.z", "subject": "other"}, idempotency_key="e1"
    )

    outcome = await gate.submit(other, requested_by="agent")

    assert (outcome.kind, outcome.reason) == (GateKind.DENIED, "idempotency_key_conflict")
