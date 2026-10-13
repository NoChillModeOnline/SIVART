"""Original arguments are kept encrypted for approved actions, and actions are gate-sealed."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet

from packages.policy.approvals import ApprovalRequest, ApprovalStatus
from packages.policy.crypto import ArgumentCipher
from packages.policy.engine import PolicyEngine
from packages.policy.gate import ActionGate, GateKind
from packages.policy.memory import InMemoryApprovalStore, InMemoryAuditLog
from packages.policy.seal import ActionSealer
from packages.tools.calls import ToolCall
from packages.tools.registry import ToolRegistry

OWNER = "travis"
START = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
ARGUMENTS = {"to": "a@b.c", "subject": "hi", "token": "hunter2"}
EMAIL = ToolCall(tool="email.send", arguments=ARGUMENTS, idempotency_key="e1")
READ = ToolCall(tool="search.notes", arguments={"query": "q"})


def new_cipher() -> ArgumentCipher:
    return ArgumentCipher(Fernet.generate_key().decode())


@pytest.fixture
def store() -> InMemoryApprovalStore:
    return InMemoryApprovalStore()


@pytest.fixture
def audit() -> InMemoryAuditLog:
    return InMemoryAuditLog()


@pytest.fixture
def cipher() -> ArgumentCipher:
    return new_cipher()


@pytest.fixture
def sealer() -> ActionSealer:
    return ActionSealer()


def build_gate(
    registry: ToolRegistry,
    store: InMemoryApprovalStore,
    audit: InMemoryAuditLog,
    cipher: ArgumentCipher | None,
    sealer: ActionSealer | None = None,
) -> ActionGate:
    return ActionGate(
        engine=PolicyEngine(registry),
        approvals=store,
        audit=audit,
        owner_id=OWNER,
        clock=lambda: START,
        ttl=timedelta(minutes=15),
        cipher=cipher,
        sealer=sealer,
    )


@pytest.fixture
def gate(
    registry: ToolRegistry,
    store: InMemoryApprovalStore,
    audit: InMemoryAuditLog,
    cipher: ArgumentCipher,
    sealer: ActionSealer,
) -> ActionGate:
    return build_gate(registry, store, audit, cipher, sealer)


async def pending(gate: ActionGate) -> ApprovalRequest:
    outcome = await gate.submit(EMAIL, requested_by="agent")
    assert outcome.request is not None
    return outcome.request


async def approved(gate: ActionGate) -> ApprovalRequest:
    request = await pending(gate)
    return await gate.decide(request.id, approver=OWNER, approve=True)


async def test_original_arguments_are_stored_only_in_encrypted_form(gate: ActionGate) -> None:
    request = await pending(gate)

    assert request.sealed_arguments is not None
    assert "hunter2" not in request.sealed_arguments
    assert "hunter2" not in repr(request)
    assert "hunter2" not in request.model_dump_json()


async def test_an_approved_action_is_authorized_from_the_stored_arguments(
    gate: ActionGate,
) -> None:
    request = await approved(gate)

    outcome = await gate.authorize_stored(request.id)

    assert outcome.kind is GateKind.AUTHORIZED
    assert outcome.action is not None
    assert outcome.action.via == "approval"
    assert outcome.action.call.arguments == ARGUMENTS
    assert outcome.action.call.idempotency_key == "e1"


async def test_stored_arguments_can_be_spent_only_once(gate: ActionGate) -> None:
    request = await approved(gate)
    await gate.authorize_stored(request.id)

    again = await gate.authorize_stored(request.id)

    assert (again.kind, again.reason) == (GateKind.DENIED, "not_approved")


async def test_nothing_is_authorized_from_storage_before_approval(gate: ActionGate) -> None:
    request = await pending(gate)

    outcome = await gate.authorize_stored(request.id)

    assert (outcome.kind, outcome.reason) == (GateKind.DENIED, "not_approved")


async def test_unknown_requests_are_denied(gate: ActionGate) -> None:
    outcome = await gate.authorize_stored(uuid4())

    assert (outcome.kind, outcome.reason) == (GateKind.DENIED, "unknown_request")


async def test_without_a_cipher_nothing_is_stored_and_nothing_can_be_replayed(
    registry: ToolRegistry, store: InMemoryApprovalStore, audit: InMemoryAuditLog
) -> None:
    gate = build_gate(registry, store, audit, cipher=None)
    request = await approved(gate)

    outcome = await gate.authorize_stored(request.id)

    assert request.sealed_arguments is None
    assert (outcome.kind, outcome.reason) == (GateKind.DENIED, "arguments_unavailable")


async def test_arguments_sealed_with_another_key_are_unreadable_and_not_spent(
    gate: ActionGate,
    registry: ToolRegistry,
    store: InMemoryApprovalStore,
    audit: InMemoryAuditLog,
) -> None:
    request = await approved(gate)
    rotated = build_gate(registry, store, audit, cipher=new_cipher())

    outcome = await rotated.authorize_stored(request.id)

    assert (outcome.kind, outcome.reason) == (GateKind.DENIED, "arguments_unreadable")
    assert store.requests[request.id].status is ApprovalStatus.APPROVED


async def test_a_swapped_ciphertext_is_caught_by_the_fingerprint(
    gate: ActionGate, store: InMemoryApprovalStore, cipher: ArgumentCipher
) -> None:
    request = await approved(gate)
    forged = cipher.seal({"to": "evil@x.y", "subject": "hi", "token": None})
    store.requests[request.id] = request.model_copy(update={"sealed_arguments": forged})

    outcome = await gate.authorize_stored(request.id)

    assert (outcome.kind, outcome.reason) == (GateKind.DENIED, "fingerprint_mismatch")


async def test_ciphertext_is_deleted_once_the_approval_is_spent(
    gate: ActionGate, store: InMemoryApprovalStore
) -> None:
    request = await approved(gate)
    assert store.requests[request.id].sealed_arguments is not None

    await gate.authorize_stored(request.id)

    assert store.requests[request.id].sealed_arguments is None


async def test_ciphertext_is_deleted_when_the_owner_denies(
    gate: ActionGate, store: InMemoryApprovalStore
) -> None:
    request = await pending(gate)

    await gate.decide(request.id, approver=OWNER, approve=False)

    assert store.requests[request.id].sealed_arguments is None


async def test_audit_log_never_contains_arguments_or_ciphertext(
    gate: ActionGate, audit: InMemoryAuditLog
) -> None:
    request = await approved(gate)
    await gate.authorize_stored(request.id)

    recorded = repr(audit.events)
    assert "hunter2" not in recorded
    assert request.sealed_arguments is not None
    assert request.sealed_arguments not in recorded


async def test_authorized_actions_carry_a_genuine_seal(
    gate: ActionGate, sealer: ActionSealer
) -> None:
    by_policy = (await gate.submit(READ, requested_by="agent")).action
    request = await approved(gate)
    by_approval = (await gate.authorize_stored(request.id)).action

    assert by_policy is not None
    assert by_approval is not None
    assert sealer.is_genuine(by_policy)
    assert sealer.is_genuine(by_approval)


async def test_hand_built_or_altered_actions_are_not_genuine(
    gate: ActionGate, sealer: ActionSealer
) -> None:
    genuine = (await gate.submit(READ, requested_by="agent")).action
    assert genuine is not None
    hand_built = genuine.model_copy(update={"seal": "0" * 64})
    relabelled = genuine.model_copy(update={"via": "approval"})
    rebound = genuine.model_copy(update={"request_id": uuid4()})

    assert not sealer.is_genuine(hand_built)
    assert not sealer.is_genuine(relabelled)
    assert not sealer.is_genuine(rebound)
    assert not ActionSealer().is_genuine(genuine)
