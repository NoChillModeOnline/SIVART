from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from packages.observability.logging import REDACTED
from packages.policy.approvals import (
    ApprovalError,
    ApprovalRequest,
    ApprovalStatus,
    approve,
    consume,
    create_request,
    deny,
    expire_if_due,
)
from packages.tools.calls import ToolCall, ValidatedCall, validate_call
from packages.tools.registry import ToolRegistry

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
TTL = timedelta(minutes=15)
LATER = NOW + timedelta(minutes=5)
TOO_LATE = NOW + TTL + timedelta(seconds=1)


def email(registry: ToolRegistry, **overrides: str) -> ValidatedCall:
    arguments = {"to": "a@b.c", "subject": "hello", **overrides}
    return validate_call(
        registry, ToolCall(tool="email.send", arguments=arguments, idempotency_key="k1")
    )


@pytest.fixture
def pending(registry: ToolRegistry) -> ApprovalRequest:
    return create_request(email(registry), requested_by="agent", now=NOW, ttl=TTL)


def test_new_requests_are_pending_and_expire_after_the_ttl(pending: ApprovalRequest) -> None:
    assert pending.status is ApprovalStatus.PENDING
    assert pending.expires_at == NOW + TTL
    assert pending.tool == "email.send"


def test_naive_timestamps_are_rejected(registry: ToolRegistry) -> None:
    with pytest.raises(ValueError, match="timezone"):
        create_request(email(registry), requested_by="agent", now=datetime(2026, 1, 1), ttl=TTL)


def test_arguments_are_stored_redacted_but_fingerprint_covers_the_real_ones(
    registry: ToolRegistry,
) -> None:
    call = email(registry, token="hunter2")

    request = create_request(call, requested_by="agent", now=NOW, ttl=TTL)

    assert request.arguments_redacted["token"] == REDACTED
    assert "hunter2" not in repr(request)
    assert request.fingerprint == call.fingerprint


def test_hidden_fields_tell_the_approver_what_was_redacted(
    registry: ToolRegistry, pending: ApprovalRequest
) -> None:
    hidden = create_request(
        email(registry, token="hunter2"), requested_by="agent", now=NOW, ttl=TTL
    )

    assert hidden.hidden_fields == ("token",)
    assert pending.hidden_fields == ()


def test_consume_rejects_a_different_idempotency_key(
    registry: ToolRegistry, pending: ApprovalRequest
) -> None:
    approved = approve(pending, approver="travis", now=LATER)
    same_arguments_other_key = validate_call(
        registry,
        ToolCall(
            tool="email.send",
            arguments={"to": "a@b.c", "subject": "hello"},
            idempotency_key="a-different-key",
        ),
    )

    with pytest.raises(ApprovalError) as info:
        consume(approved, same_arguments_other_key, now=LATER)

    assert info.value.code == "idempotency_key_mismatch"


def test_approve_records_who_and_when(pending: ApprovalRequest) -> None:
    approved = approve(pending, approver="travis", now=LATER)

    assert approved.status is ApprovalStatus.APPROVED
    assert approved.decided_by == "travis"
    assert approved.decided_at == LATER


def test_deny_records_who_and_when(pending: ApprovalRequest) -> None:
    denied = deny(pending, approver="travis", now=LATER)

    assert denied.status is ApprovalStatus.DENIED
    assert denied.decided_by == "travis"


def test_a_request_can_only_be_decided_once(pending: ApprovalRequest) -> None:
    approved = approve(pending, approver="travis", now=LATER)

    denied = deny(pending, approver="travis", now=LATER)

    with pytest.raises(ApprovalError) as approve_again:
        approve(approved, approver="travis", now=LATER)
    with pytest.raises(ApprovalError) as approve_after_deny:
        approve(denied, approver="travis", now=LATER)
    with pytest.raises(ApprovalError) as deny_again:
        deny(denied, approver="travis", now=LATER)

    assert approve_again.value.code == "not_pending"
    assert approve_after_deny.value.code == "not_pending"
    assert deny_again.value.code == "not_pending"


def test_an_approval_can_be_revoked_until_it_is_spent(
    registry: ToolRegistry, pending: ApprovalRequest
) -> None:
    approved = approve(pending, approver="travis", now=LATER)
    spent = consume(approved, email(registry), now=LATER)

    revoked = deny(approved, approver="travis", now=LATER)

    assert revoked.status is ApprovalStatus.DENIED
    assert revoked.sealed_arguments is None
    with pytest.raises(ApprovalError) as info:
        deny(spent, approver="travis", now=LATER)
    assert info.value.code == "not_pending"
    with pytest.raises(ApprovalError) as late:
        deny(approved, approver="travis", now=TOO_LATE)
    assert late.value.code == "expired"


def test_expired_requests_cannot_be_approved(pending: ApprovalRequest) -> None:
    with pytest.raises(ApprovalError) as info:
        approve(pending, approver="travis", now=TOO_LATE)

    assert info.value.code == "expired"


def test_consume_requires_an_approved_request(
    registry: ToolRegistry, pending: ApprovalRequest
) -> None:
    with pytest.raises(ApprovalError) as info:
        consume(pending, email(registry), now=LATER)

    assert info.value.code == "not_approved"


def test_denied_requests_cannot_be_consumed(
    registry: ToolRegistry, pending: ApprovalRequest
) -> None:
    denied = deny(pending, approver="travis", now=LATER)

    with pytest.raises(ApprovalError) as info:
        consume(denied, email(registry), now=LATER)

    assert info.value.code == "not_approved"


def test_approval_is_bound_to_the_exact_arguments(
    registry: ToolRegistry, pending: ApprovalRequest
) -> None:
    approved = approve(pending, approver="travis", now=LATER)

    with pytest.raises(ApprovalError) as info:
        consume(approved, email(registry, subject="something else"), now=LATER)

    assert info.value.code == "fingerprint_mismatch"


def test_approval_is_single_use(registry: ToolRegistry, pending: ApprovalRequest) -> None:
    approved = approve(pending, approver="travis", now=LATER)
    consumed = consume(approved, email(registry), now=LATER)

    assert consumed.status is ApprovalStatus.CONSUMED
    with pytest.raises(ApprovalError) as info:
        consume(consumed, email(registry), now=LATER)
    assert info.value.code == "not_approved"


def test_approved_requests_expire_too(registry: ToolRegistry, pending: ApprovalRequest) -> None:
    approved = approve(pending, approver="travis", now=LATER)

    with pytest.raises(ApprovalError) as info:
        consume(approved, email(registry), now=TOO_LATE)

    assert info.value.code == "expired"


def test_expire_if_due_marks_stale_open_requests(pending: ApprovalRequest) -> None:
    assert expire_if_due(pending, LATER) == pending
    assert expire_if_due(pending, TOO_LATE).status is ApprovalStatus.EXPIRED


def test_expire_if_due_leaves_terminal_requests_alone(pending: ApprovalRequest) -> None:
    denied = deny(pending, approver="travis", now=LATER)

    assert expire_if_due(denied, TOO_LATE).status is ApprovalStatus.DENIED


def test_ciphertext_is_kept_while_open_and_dropped_at_every_terminal_state(
    registry: ToolRegistry,
) -> None:
    call = email(registry)
    request = create_request(
        call, requested_by="agent", now=NOW, ttl=TTL, sealed_arguments="ciphertext"
    )
    approved = approve(request, approver="travis", now=LATER)

    assert request.sealed_arguments == "ciphertext"
    assert approved.sealed_arguments == "ciphertext"  # still needed to execute
    assert deny(request, approver="travis", now=LATER).sealed_arguments is None
    assert consume(approved, call, now=LATER).sealed_arguments is None
    assert expire_if_due(request, TOO_LATE).sealed_arguments is None
    assert expire_if_due(approved, TOO_LATE).sealed_arguments is None


def test_transitions_never_mutate_the_original(pending: ApprovalRequest) -> None:
    approve(pending, approver="travis", now=LATER)

    assert pending.status is ApprovalStatus.PENDING
    with pytest.raises(ValidationError):
        pending.status = ApprovalStatus.APPROVED  # type: ignore[misc]
