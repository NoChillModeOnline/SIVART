"""The executor runs only genuine, gate-sealed actions, once, and audits every attempt."""

import asyncio
import io
from datetime import timedelta
from typing import Any

import pytest
from pydantic import BaseModel

from packages.observability.logging import configure_logging
from packages.orchestrator.service import DEFAULT_RUNNING_LEASE
from packages.policy.approvals import ApprovalStatus
from packages.policy.engine import PolicyEngine
from packages.policy.executor import DEFAULT_HANDLER_TIMEOUT, ExecutionStatus, Executor
from packages.policy.gate import ActionGate
from packages.policy.memory import InMemoryApprovalStore, InMemoryAuditLog
from packages.policy.models import AuditEvent, AuthorizedAction
from packages.policy.seal import ActionSealer
from packages.tools.calls import ToolCall
from packages.tools.registry import ToolRegistry

NOTE = ToolCall(tool="notes.create", arguments={"title": "t"}, idempotency_key="n1")
OTHER_NOTE = ToolCall(tool="notes.create", arguments={"title": "other"}, idempotency_key="n2")
FORGED_SEAL = "f" * 64


class Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[dict[str, Any], str | None]] = []

    async def __call__(self, arguments: BaseModel, idempotency_key: str | None) -> dict[str, Any]:
        await asyncio.sleep(0)  # yield, so concurrent executions can interleave
        self.calls.append((arguments.model_dump(), idempotency_key))
        return {"ok": True}


class Exploding:
    def __init__(self, message: str = "smtp login failed password=hunter2") -> None:
        self._message = message

    async def __call__(self, arguments: BaseModel, idempotency_key: str | None) -> dict[str, Any]:
        raise RuntimeError(self._message)


class FailingAudit:
    async def append(self, event: AuditEvent) -> None:
        raise RuntimeError("audit store down")


class FlakyOnce:
    """Fails the first append, then works."""

    def __init__(self) -> None:
        self.failed = False

    async def append(self, event: AuditEvent) -> None:
        if not self.failed:
            self.failed = True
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


async def test_actions_with_a_forged_seal_are_rejected_and_nothing_runs(
    gate: ActionGate, executor: Executor, recorder: Recorder
) -> None:
    forged = (await authorize(gate)).model_copy(update={"seal": FORGED_SEAL})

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


async def test_an_action_runs_only_once(
    gate: ActionGate, executor: Executor, recorder: Recorder
) -> None:
    action = await authorize(gate)
    first = await executor.execute(action)

    second = await executor.execute(action)

    assert first.status is ExecutionStatus.SUCCEEDED
    assert (second.status, second.reason) == (ExecutionStatus.REJECTED, "replayed_action")
    assert len(recorder.calls) == 1


async def test_concurrent_replays_of_one_action_run_once(
    gate: ActionGate, executor: Executor, recorder: Recorder
) -> None:
    action = await authorize(gate)

    results = await asyncio.gather(*(executor.execute(action) for _ in range(5)))

    assert [r.status for r in results].count(ExecutionStatus.SUCCEEDED) == 1
    assert len(recorder.calls) == 1


async def test_a_fresh_authorization_of_the_same_call_can_run_again(
    gate: ActionGate, executor: Executor, recorder: Recorder
) -> None:
    await executor.execute(await authorize(gate))

    result = await executor.execute(await authorize(gate))

    assert result.status is ExecutionStatus.SUCCEEDED
    assert len(recorder.calls) == 2


async def test_stale_actions_are_rejected(
    gate: ActionGate, recorder: Recorder, sealer: ActionSealer, audit: InMemoryAuditLog
) -> None:
    action = await authorize(gate)
    late = action.issued_at + timedelta(minutes=6)
    executor = Executor(
        handlers={"notes.create": recorder}, sealer=sealer, audit=audit, clock=lambda: late
    )

    result = await executor.execute(action)

    assert (result.status, result.reason) == (ExecutionStatus.REJECTED, "expired_action")
    assert recorder.calls == []


async def test_backdating_an_action_breaks_its_seal(
    gate: ActionGate, executor: Executor, recorder: Recorder
) -> None:
    action = await authorize(gate)
    await executor.execute(action)
    renamed = action.model_copy(update={"nonce": "0" * 32})
    redated = action.model_copy(update={"issued_at": action.issued_at + timedelta(seconds=1)})

    results = [await executor.execute(renamed), await executor.execute(redated)]

    assert [r.reason for r in results] == ["forged_action", "forged_action"]
    assert len(recorder.calls) == 1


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


async def test_handler_error_messages_never_reach_the_logs(
    gate: ActionGate, sealer: ActionSealer, audit: InMemoryAuditLog
) -> None:
    stream = io.StringIO()
    configure_logging(stream=stream)
    handler = Exploding("vault refused customer-reference-91 for alice")
    executor = Executor(handlers={"notes.create": handler}, sealer=sealer, audit=audit)

    await executor.execute(await authorize(gate))

    logged = stream.getvalue()
    assert "RuntimeError" in logged
    assert "customer-reference-91" not in logged
    assert "alice" not in logged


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
    await executor.execute(genuine.model_copy(update={"seal": FORGED_SEAL}))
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


EMAIL = ToolCall(tool="email.send", arguments={"to": "a@b.c", "subject": "s"}, idempotency_key="e1")


class Hanging:
    def __init__(self) -> None:
        self.started = asyncio.Event()

    async def __call__(self, arguments: BaseModel, idempotency_key: str | None) -> dict[str, Any]:
        self.started.set()
        await asyncio.Event().wait()
        return {}


def status_of(store: InMemoryApprovalStore, action: AuthorizedAction) -> ApprovalStatus:
    assert action.request_id is not None
    return store.requests[action.request_id].status


async def approved_action(
    registry: ToolRegistry, sealer: ActionSealer
) -> tuple[ActionGate, InMemoryApprovalStore, AuthorizedAction]:
    store = InMemoryApprovalStore()
    gate = ActionGate(
        engine=PolicyEngine(registry),
        approvals=store,
        audit=InMemoryAuditLog(),
        owner_id="travis",
        sealer=sealer,
    )
    pending = await gate.submit(EMAIL, requested_by="agent")
    assert pending.request is not None
    await gate.decide(pending.request.id, approver="travis", approve=True)
    outcome = await gate.authorize_approved(pending.request.id, EMAIL)
    assert outcome.action is not None
    return gate, store, outcome.action


async def test_an_audit_failure_before_the_handler_marks_the_approval_failed(
    registry: ToolRegistry, sealer: ActionSealer, recorder: Recorder
) -> None:
    gate, store, action = await approved_action(registry, sealer)
    executor = Executor(
        handlers={"email.send": recorder},
        sealer=sealer,
        audit=FailingAudit(),
        on_abort=gate.mark_failed,
    )

    with pytest.raises(RuntimeError, match="audit store down"):
        await executor.execute(action)

    assert recorder.calls == []
    assert status_of(store, action) is ApprovalStatus.FAILED


async def test_cancelling_a_running_action_leaves_the_approval_spent(
    registry: ToolRegistry, sealer: ActionSealer, audit: InMemoryAuditLog
) -> None:
    """Once the handler was called its effect is unknown, so the key must stay spent."""
    gate, store, action = await approved_action(registry, sealer)
    hanging = Hanging()
    executor = Executor(
        handlers={"email.send": hanging}, sealer=sealer, audit=audit, on_abort=gate.mark_failed
    )

    task = asyncio.create_task(executor.execute(action))
    await hanging.started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert status_of(store, action) is ApprovalStatus.CONSUMED


async def test_an_aborted_action_still_cannot_be_replayed(
    registry: ToolRegistry, sealer: ActionSealer, recorder: Recorder
) -> None:
    gate, _, action = await approved_action(registry, sealer)
    executor = Executor(
        handlers={"email.send": recorder},
        sealer=sealer,
        audit=FlakyOnce(),
        on_abort=gate.mark_failed,
    )
    with pytest.raises(RuntimeError):
        await executor.execute(action)

    replay = await executor.execute(action)

    assert (replay.status, replay.reason) == (ExecutionStatus.REJECTED, "replayed_action")
    assert recorder.calls == []


async def test_a_successful_run_is_never_marked_failed(
    registry: ToolRegistry, sealer: ActionSealer, audit: InMemoryAuditLog, recorder: Recorder
) -> None:
    gate, store, action = await approved_action(registry, sealer)
    executor = Executor(
        handlers={"email.send": recorder}, sealer=sealer, audit=audit, on_abort=gate.mark_failed
    )

    await executor.execute(action)
    replay = await executor.execute(action)  # rejected as replayed: must not flip the status

    assert replay.reason == "replayed_action"
    assert status_of(store, action) is ApprovalStatus.CONSUMED


async def test_a_forged_action_cannot_fail_someone_elses_approval(
    registry: ToolRegistry, sealer: ActionSealer, audit: InMemoryAuditLog, recorder: Recorder
) -> None:
    gate, store, action = await approved_action(registry, sealer)
    executor = Executor(
        handlers={"email.send": recorder}, sealer=sealer, audit=audit, on_abort=gate.mark_failed
    )

    await executor.execute(action.model_copy(update={"seal": FORGED_SEAL}))

    assert status_of(store, action) is ApprovalStatus.CONSUMED


SHORT = timedelta(milliseconds=50)


async def test_a_handler_that_never_returns_times_out_as_a_failed_result(
    gate: ActionGate, sealer: ActionSealer, audit: InMemoryAuditLog
) -> None:
    hanging = Hanging()
    executor = Executor(
        handlers={"notes.create": hanging}, sealer=sealer, audit=audit, handler_timeout=SHORT
    )

    result = await executor.execute(await authorize(gate))

    assert (result.status, result.reason) == (ExecutionStatus.FAILED, "handler_timeout")
    assert hanging.started.is_set()
    assert [(e.event_type, e.reason) for e in audit.events if e.actor == "executor"] == [
        ("execution_started", None),
        ("execution_failed", "handler_timeout"),
    ]


async def test_a_timed_out_action_cannot_be_replayed(
    gate: ActionGate, sealer: ActionSealer, audit: InMemoryAuditLog
) -> None:
    """The effect is unknown after a timeout, so the same sealed action must never run again."""
    executor = Executor(
        handlers={"notes.create": Hanging()}, sealer=sealer, audit=audit, handler_timeout=SHORT
    )
    action = await authorize(gate)

    await executor.execute(action)
    again = await executor.execute(action)

    assert (again.status, again.reason) == (ExecutionStatus.REJECTED, "replayed_action")


async def test_a_handler_inside_the_timeout_is_unaffected(
    gate: ActionGate, sealer: ActionSealer, audit: InMemoryAuditLog, recorder: Recorder
) -> None:
    executor = Executor(
        handlers={"notes.create": recorder},
        sealer=sealer,
        audit=audit,
        handler_timeout=timedelta(1),
    )

    result = await executor.execute(await authorize(gate))

    assert result.status is ExecutionStatus.SUCCEEDED
    assert len(recorder.calls) == 1


async def test_a_timeout_raised_by_the_handler_itself_keeps_its_own_reason(
    gate: ActionGate, sealer: ActionSealer, audit: InMemoryAuditLog
) -> None:
    class OwnTimeout:
        async def __call__(
            self, arguments: BaseModel, idempotency_key: str | None
        ) -> dict[str, Any]:
            raise TimeoutError("upstream took too long")

    executor = Executor(
        handlers={"notes.create": OwnTimeout()},
        sealer=sealer,
        audit=audit,
        handler_timeout=timedelta(1),
    )

    result = await executor.execute(await authorize(gate))

    assert (result.status, result.reason) == (ExecutionStatus.FAILED, "TimeoutError")


def test_the_handler_timeout_ends_well_before_the_reconcile_lease() -> None:
    """Otherwise reconcile could read back while a handler is still running."""
    assert DEFAULT_HANDLER_TIMEOUT * 2 <= DEFAULT_RUNNING_LEASE
