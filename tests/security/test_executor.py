"""The executor runs only genuine, gate-sealed actions and audits every attempt."""

from typing import Any

import pytest
from pydantic import BaseModel

from packages.policy.engine import PolicyEngine
from packages.policy.executor import ExecutionStatus, Executor
from packages.policy.gate import ActionGate
from packages.policy.memory import InMemoryApprovalStore, InMemoryAuditLog
from packages.policy.models import AuditEvent, AuthorizedAction
from packages.policy.seal import ActionSealer
from packages.tools.calls import ToolCall
from packages.tools.registry import ToolRegistry

NOTE = ToolCall(tool="notes.create", arguments={"title": "t"}, idempotency_key="n1")
OTHER_NOTE = ToolCall(tool="notes.create", arguments={"title": "other"}, idempotency_key="n2")


class Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[dict[str, Any], str | None]] = []

    async def __call__(self, arguments: BaseModel, idempotency_key: str | None) -> dict[str, Any]:
        self.calls.append((arguments.model_dump(), idempotency_key))
        return {"ok": True}


class Exploding:
    async def __call__(self, arguments: BaseModel, idempotency_key: str | None) -> dict[str, Any]:
        raise RuntimeError("smtp login failed password=hunter2")


class FailingAudit:
    async def append(self, event: AuditEvent) -> None:
        raise RuntimeError("audit store down")


@pytest.fixture
def sealer() -> ActionSealer:
    return ActionSealer()


@pytest.fixture
def audit() -> InMemoryAuditLog:
    return InMemoryAuditLog()


@pytest.fixture
def recorder() -> Recorder:
    return Recorder()


def build_gate(registry: ToolRegistry, audit: InMemoryAuditLog, sealer: ActionSealer) -> ActionGate:
    return ActionGate(
        engine=PolicyEngine(registry, internal_write_allowlist=["notes.create"]),
        approvals=InMemoryApprovalStore(),
        audit=audit,
        owner_id="travis",
        sealer=sealer,
    )


@pytest.fixture
def gate(registry: ToolRegistry, audit: InMemoryAuditLog, sealer: ActionSealer) -> ActionGate:
    return build_gate(registry, audit, sealer)


@pytest.fixture
def executor(recorder: Recorder, sealer: ActionSealer, audit: InMemoryAuditLog) -> Executor:
    return Executor(handlers={"notes.create": recorder}, sealer=sealer, audit=audit)


async def authorize(gate: ActionGate, call: ToolCall = NOTE) -> AuthorizedAction:
    outcome = await gate.submit(call, requested_by="agent")
    assert outcome.action is not None
    return outcome.action


async def test_runs_the_handler_for_a_gate_authorized_action(
    gate: ActionGate, executor: Executor, recorder: Recorder
) -> None:
    result = await executor.execute(await authorize(gate))

    assert result.status is ExecutionStatus.SUCCEEDED
    assert result.output == {"ok": True}
    assert recorder.calls == [({"title": "t", "body": ""}, "n1")]


async def test_hand_built_actions_are_rejected_and_nothing_runs(
    gate: ActionGate, executor: Executor, recorder: Recorder
) -> None:
    genuine = await authorize(gate)
    forged = AuthorizedAction(call=genuine.call, via="policy", seal="f" * 64)

    result = await executor.execute(forged)

    assert (result.status, result.reason) == (ExecutionStatus.REJECTED, "forged_action")
    assert recorder.calls == []


async def test_actions_from_another_gate_are_rejected(
    registry: ToolRegistry, audit: InMemoryAuditLog, executor: Executor, recorder: Recorder
) -> None:
    foreign = await authorize(build_gate(registry, audit, ActionSealer()))

    result = await executor.execute(foreign)

    assert result.status is ExecutionStatus.REJECTED
    assert recorder.calls == []


async def test_an_action_whose_call_was_swapped_is_rejected(
    gate: ActionGate, executor: Executor, recorder: Recorder
) -> None:
    genuine = await authorize(gate)
    other = await authorize(gate, OTHER_NOTE)
    swapped = genuine.model_copy(update={"call": other.call})

    result = await executor.execute(swapped)

    assert result.status is ExecutionStatus.REJECTED
    assert recorder.calls == []


async def test_tools_without_a_handler_are_rejected(
    gate: ActionGate, sealer: ActionSealer, audit: InMemoryAuditLog
) -> None:
    executor = Executor(handlers={}, sealer=sealer, audit=audit)

    result = await executor.execute(await authorize(gate))

    assert (result.status, result.reason) == (ExecutionStatus.REJECTED, "no_handler")


async def test_handler_failures_are_reported_without_leaking_details(
    gate: ActionGate, sealer: ActionSealer, audit: InMemoryAuditLog
) -> None:
    executor = Executor(handlers={"notes.create": Exploding()}, sealer=sealer, audit=audit)

    result = await executor.execute(await authorize(gate))

    assert (result.status, result.reason) == (ExecutionStatus.FAILED, "RuntimeError")
    assert "hunter2" not in repr(result)
    assert "hunter2" not in repr(audit.events)


async def test_every_execution_is_audited_in_order(
    gate: ActionGate, executor: Executor, audit: InMemoryAuditLog
) -> None:
    action = await authorize(gate)

    await executor.execute(action)

    assert [event.event_type for event in audit.events] == [
        "call_evaluated",
        "execution_started",
        "execution_succeeded",
    ]
    assert {event.fingerprint for event in audit.events} == {action.call.fingerprint}


async def test_rejections_and_failures_are_audited(
    gate: ActionGate, sealer: ActionSealer, executor: Executor, audit: InMemoryAuditLog
) -> None:
    genuine = await authorize(gate)
    await executor.execute(AuthorizedAction(call=genuine.call, via="policy", seal="f" * 64))
    failing = Executor(handlers={"notes.create": Exploding()}, sealer=sealer, audit=audit)
    await failing.execute(genuine)

    recorded = [(event.event_type, event.reason) for event in audit.events]
    assert ("execution_rejected", "forged_action") in recorded
    assert ("execution_failed", "RuntimeError") in recorded


async def test_nothing_runs_when_the_audit_log_is_down(
    gate: ActionGate, sealer: ActionSealer, recorder: Recorder
) -> None:
    action = await authorize(gate)
    executor = Executor(handlers={"notes.create": recorder}, sealer=sealer, audit=FailingAudit())

    with pytest.raises(RuntimeError, match="audit store down"):
        await executor.execute(action)

    assert recorder.calls == []
