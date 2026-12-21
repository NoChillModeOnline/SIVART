"""Orchestration: signal -> work order -> gate -> executor -> receipt -> independent verification.

Nothing here authorizes anything. The planner picks the tool from code, the ActionGate decides, the
Executor runs, and a registered verifier reads the effect back through its own path. A work order is
`completed` only when that read-back passes. Every transition is stored before it is acknowledged,
and after an interrupted action the service reconciles by reading back: it never resends.
"""

from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

import structlog

from packages.core.clock import utc_now
from packages.orchestrator.intake import build_signal
from packages.orchestrator.models import (
    ActionReceipt,
    Blocked,
    Plan,
    Step,
    WorkOrder,
    WorkOrderEvent,
    WorkOrderStatus,
)
from packages.orchestrator.models import WorkOrderStatus as S
from packages.orchestrator.planner import plan_signal
from packages.orchestrator.store import WorkOrderStore
from packages.orchestrator.transitions import can_transition
from packages.policy.approvals import ApprovalError, ApprovalRequest, ApprovalStatus, expire_if_due
from packages.policy.executor import ExecutionStatus, Executor
from packages.policy.gate import ActionGate, GateKind
from packages.policy.models import ApprovalStore
from packages.tools.calls import ToolCall
from packages.verification.models import VerificationResult, VerificationStatus
from packages.verification.registry import UnknownVerifierError, VerifierRegistry

# A RUNNING, READY or VERIFYING order is only reconcilable this long after its last move. The
# executor sets no handler deadline, so this is the longest we are willing to wait for a handler
# that may still be writing; a read-back inside it could wrongly find nothing and fail the order.
DEFAULT_RUNNING_LEASE = timedelta(minutes=10)
# The adapter a receipt names, by tool. A tool missing here is labelled by its own name.
DEFAULT_ADAPTER_NAMES: Mapping[str, str] = {"fake.tasks.create": "fake"}

log = structlog.get_logger(__name__)

# Orders a crash can strand; `reconcile` settles each by read-back.
_IN_FLIGHT = (S.READY, S.RUNNING, S.VERIFYING, S.NEEDS_RECONCILIATION)


class OrchestratorError(Exception):
    """A request was refused. `code` is a stable machine-readable reason; never a message."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class WorkOrderBundle:
    """Everything the API shows about one work order."""

    work_order: WorkOrder
    steps: list[Step]
    events: list[WorkOrderEvent]
    approval: ApprovalRequest | None
    receipt: ActionReceipt | None
    verification: VerificationResult | None


class OrchestratorService:
    def __init__(
        self,
        *,
        store: WorkOrderStore,
        gate: ActionGate,
        executor: Executor,
        approvals: ApprovalStore,
        verifiers: VerifierRegistry,
        owner_id: str,
        clock: Callable[[], datetime] = utc_now,
        running_lease: timedelta = DEFAULT_RUNNING_LEASE,
        adapter_names: Mapping[str, str] = DEFAULT_ADAPTER_NAMES,
        notes_enabled: bool = False,
    ) -> None:
        self._store = store
        self._gate = gate
        self._executor = executor
        self._approvals = approvals
        self._verifiers = verifiers
        self._owner_id = owner_id
        self._clock = clock
        self._running_lease = running_lease
        self._adapter_names = adapter_names
        self._notes_enabled = notes_enabled

    # ---- intake -------------------------------------------------------------------------------

    async def submit_signal(
        self, text: str, *, dedupe_key: str | None = None
    ) -> tuple[WorkOrder, bool]:
        """Capture, plan and park for approval. The bool is False for a duplicate signal.

        A duplicate of an order interrupted at CAPTURED or PLANNED resumes it. The step key is
        stored, so repeating the gate call replays the same approval request, never a second one.
        A dedupe key reused with different text raises `dedupe_conflict`.
        """
        now = self._clock()
        signal = build_signal(text, dedupe_key=dedupe_key, now=now)  # InvalidSignalError
        order_id = uuid4()
        plan = plan_signal(signal, order_id, now, notes_enabled=self._notes_enabled)
        captured = WorkOrder(
            id=order_id,
            signal_id=signal.id,
            type=None if isinstance(plan, Blocked) else plan.type,
            status=S.CAPTURED,
            params={} if isinstance(plan, Blocked) else plan.params,
            requested_by=self._owner_id,
            created_at=now,
            updated_at=now,
        )
        order, created = await self._store.create(signal, captured)
        if created:
            try:
                return await self._advance(order, plan), True
            except OrchestratorError:  # a duplicate submit advanced it first; its result stands
                return await self._require(order.id), True
        earlier = await self._store.signal(order.id)
        if earlier is None or earlier.text.casefold() != signal.text.casefold():
            raise OrchestratorError("dedupe_conflict")  # same key, different request
        if order.status not in (S.CAPTURED, S.PLANNED):
            return order, False
        resume = None
        if order.status is S.CAPTURED and not await self._store.steps(order.id):
            resume = plan_signal(earlier, order.id, now, notes_enabled=self._notes_enabled)
        try:
            return await self._advance(order, resume), False
        except OrchestratorError:  # the original caller is still moving it; its result stands
            return await self._require(order.id), False

    async def _advance(self, order: WorkOrder, plan: Plan | Blocked | None) -> WorkOrder:
        """CAPTURED -> PLANNED -> AWAITING_APPROVAL (or BLOCKED/DENIED/FAILED), resumably."""
        planned = order
        if order.status is S.CAPTURED:
            if isinstance(plan, Blocked):
                return await self._move(order, S.BLOCKED, reason=plan.reason)
            if plan is not None:
                await self._store.add_steps(order.id, plan.steps)
            planned = await self._move(order, S.PLANNED)
        # The key always comes from the stored step: a racing resume may have stored its own first,
        # and the generic execute route recognises a work-order approval by tool and stored key.
        # Tool and arguments stay the planner's own output when this call planned them, so a store
        # that hands back a different step cannot change what is put up for approval.
        stored = (await self._store.steps(order.id))[0]
        step = plan.steps[0] if isinstance(plan, Plan) else stored
        call = ToolCall(
            tool=step.tool, arguments=step.arguments, idempotency_key=stored.idempotency_key
        )
        try:
            outcome = await self._gate.submit(call, requested_by=self._owner_id)
        except Exception as exc:  # boundary: e.g. the audit log is down; the gate failed closed
            log.warning("workorder.gate_failed", error_type=type(exc).__name__)
            return await self._move(planned, S.FAILED, reason="gate_error")
        if outcome.kind is GateKind.PENDING and outcome.request is not None:
            parked = await self._move(
                planned,
                S.AWAITING_APPROVAL,
                reason=outcome.reason,
                approval_request_id=outcome.request.id,
            )
            return parked
        reason = outcome.reason if outcome.kind is GateKind.DENIED else "unexpected_authorization"
        return await self._move(planned, S.DENIED, reason=reason)

    # ---- execution ----------------------------------------------------------------------------

    async def execute(self, work_order_id: UUID) -> WorkOrder:
        """Run the approved step once, then verify it. Refusals raise OrchestratorError."""
        order = await self._require(work_order_id)
        request_id = order.approval_request_id
        if order.status is not S.AWAITING_APPROVAL or request_id is None:
            raise OrchestratorError("not_awaiting_approval")
        request = await self._approvals.get(request_id)
        if request is None:
            raise OrchestratorError("unknown_approval")
        lapsed = await self._lapse(request)
        if lapsed.status is ApprovalStatus.PENDING:
            raise OrchestratorError("approval_pending")
        if lapsed.status in (ApprovalStatus.DENIED, ApprovalStatus.EXPIRED):
            reason = (
                "approval_denied" if lapsed.status is ApprovalStatus.DENIED else "approval_expired"
            )
            return await self._move(order, S.DENIED, reason=reason)
        if lapsed.status is not ApprovalStatus.APPROVED:
            # Consumed or failed by something other than this order (the effect may have run):
            # settle it by read-back, never by sending again.
            return await self._move(order, S.NEEDS_RECONCILIATION, reason="approval_consumed")

        ready = await self._move(order, S.READY)  # compare-and-set: one concurrent caller wins
        step = (await self._store.steps(ready.id))[0]
        call = ToolCall(
            tool=step.tool, arguments=step.arguments, idempotency_key=step.idempotency_key
        )
        gated = await self._gate.authorize_approved(request_id, call)
        if gated.action is None:
            return await self._move(ready, S.DENIED, reason=gated.reason)
        try:
            running = await self._move(ready, S.RUNNING)
        except OrchestratorError:
            # The owner cancelled in between: the approval is spent and nothing will run. Record
            # that as the gate does; left `consumed` it would read as executed.
            await self._gate.mark_failed(request_id)
            raise

        result = await self._executor.execute(gated.action)
        if result.status is not ExecutionStatus.SUCCEEDED:
            await self._gate.mark_failed(request_id)
            if result.status is ExecutionStatus.REJECTED:
                return await self._move(running, S.FAILED, reason=result.reason)
            # The handler raised: whether the effect happened is unknown. Read it back later.
            return await self._move(running, S.NEEDS_RECONCILIATION, reason=result.reason)

        receipt = self._receipt(running, step, "executor")
        await self._store.add_receipt(receipt)  # a crash before this line is what reconcile fixes
        return await self._after_effect(running, step, S.VERIFYING)

    async def reconcile(self, work_order_id: UUID) -> WorkOrder:
        """Settle an interrupted action by reading the effect back. Never calls the tool again."""
        order = await self._require(work_order_id)
        if order.status in (S.RUNNING, S.READY, S.VERIFYING):
            if self._clock() - order.updated_at < self._running_lease:
                raise OrchestratorError("too_recent")  # a handler may still be writing
            spent: UUID | None = None
            if order.status is S.READY:
                # READY never sent anything. If the approval is still unspent, go back and wait.
                request_id = order.approval_request_id
                request = None if request_id is None else await self._approvals.get(request_id)
                if request is not None and request.status is ApprovalStatus.APPROVED:
                    return await self._move(
                        order, S.AWAITING_APPROVAL, reason="returned_before_run"
                    )
                if request is not None and request.status is ApprovalStatus.CONSUMED:
                    spent = request.id
            if order.status is not S.VERIFYING:
                order = await self._move(order, S.NEEDS_RECONCILIATION, reason="interrupted")
                if spent is not None:
                    # Spent by an execute that never reached RUNNING. Marked failed only after
                    # this move won: a slow execute that wins instead keeps its approval spent.
                    await self._gate.mark_failed(spent)
        elif order.status is not S.NEEDS_RECONCILIATION:
            raise OrchestratorError("not_reconcilable")
        step = (await self._store.steps(order.id))[0]
        verifying = order
        if order.status is not S.VERIFYING:
            verifying = await self._move(order, S.VERIFYING, reason="reconciling")
        return await self._verify_and_finish(verifying, step, reconciled=True)

    async def sweep_stuck(self, limit: int) -> int:
        """Reconcile in-flight orders a crash left behind. Returns how many it settled.

        Uses `reconcile`, so it only reads back, never sends again, and skips orders still inside
        the running lease. One order failing does not stop the rest.
        """
        settled = 0
        for status in _IN_FLIGHT:
            for order in await self._store.list_recent(limit, status):
                try:
                    await self.reconcile(order.id)
                except OrchestratorError:
                    continue  # too recent, or another caller moved it first
                except Exception as exc:  # boundary: one bad order must not starve the others
                    log.warning("workorder.sweep_failed", error_type=type(exc).__name__)
                    continue
                settled += 1
        return settled

    async def cancel(self, work_order_id: UUID) -> WorkOrder:
        """Stop future steps. An effect that already happened stays, shown as its own record."""
        order = await self._require(work_order_id)
        if not can_transition(order.status, S.CANCELLED):
            raise OrchestratorError("not_cancellable")
        if order.approval_request_id is not None:
            # Deny first, so an approval that was never spent cannot be spent once the order says
            # cancelled. One already spent, denied or expired refuses the decision, which is fine.
            with suppress(ApprovalError):
                await self._gate.decide(
                    order.approval_request_id, approver=self._owner_id, approve=False
                )
        effect = await self._store.receipt(order.id) is not None
        return await self._move(
            order,
            S.CANCELLED,
            reason="cancelled_after_effect" if effect else "cancelled_by_owner",
            detail={"effect_recorded": effect},
        )

    # ---- reads --------------------------------------------------------------------------------

    async def list_work_orders(
        self, limit: int, status: WorkOrderStatus | None = None
    ) -> list[WorkOrder]:
        orders = [await self._sync(o) for o in await self._store.list_recent(limit, status)]
        return [o for o in orders if status is None or o.status is status]

    async def bundle(self, work_order_id: UUID) -> WorkOrderBundle | None:
        order = await self._store.get(work_order_id)
        if order is None:
            return None
        order = await self._sync(order)
        request = (
            await self._approvals.get(order.approval_request_id)
            if order.approval_request_id is not None
            else None
        )
        return WorkOrderBundle(
            work_order=order,
            steps=await self._store.steps(order.id),
            events=await self._store.events(order.id),
            approval=None if request is None else expire_if_due(request, self._clock()),
            receipt=await self._store.receipt(order.id),
            verification=await self._store.verification(order.id),
        )

    # ---- internals ----------------------------------------------------------------------------

    async def _lapse(self, request: ApprovalRequest) -> ApprovalRequest:
        """Apply expiry to the stored approval, as the gate does."""
        lapsed = expire_if_due(request, self._clock())
        if lapsed.status is not request.status:
            await self._approvals.transition(lapsed, expected=request.status)
        return lapsed

    async def _sync(self, order: WorkOrder) -> WorkOrder:
        """Reads catch up with an approval the owner denied or that expired: awaiting -> denied.

        Idempotent: only an AWAITING_APPROVAL order moves, through the normal compare-and-set.
        """
        request_id = order.approval_request_id
        if order.status is not S.AWAITING_APPROVAL or request_id is None:
            return order
        request = await self._approvals.get(request_id)
        if request is None:
            return order
        status = (await self._lapse(request)).status
        if status not in (ApprovalStatus.DENIED, ApprovalStatus.EXPIRED):
            return order
        reason = "approval_denied" if status is ApprovalStatus.DENIED else "approval_expired"
        try:
            return await self._move(order, S.DENIED, reason=reason)
        except OrchestratorError:
            return await self._require(order.id)  # someone else moved it first

    async def _require(self, work_order_id: UUID) -> WorkOrder:
        order = await self._store.get(work_order_id)
        if order is None:
            raise OrchestratorError("unknown_work_order")
        return order

    async def _move(
        self,
        order: WorkOrder,
        to: WorkOrderStatus,
        *,
        reason: str | None = None,
        approval_request_id: UUID | None = None,
        detail: dict[str, str | int | bool | None] | None = None,
    ) -> WorkOrder:
        moved = await self._store.transition(
            order.id,
            expected=order.status,
            to=to,
            at=self._clock(),
            reason=reason,
            approval_request_id=approval_request_id,
            detail=detail,
        )
        if moved is None:
            raise OrchestratorError("conflict")  # someone else moved it first
        return moved

    def _receipt(
        self, order: WorkOrder, step: Step, source: Literal["executor", "reconciled"]
    ) -> ActionReceipt:
        return ActionReceipt(
            id=uuid4(),
            work_order_id=order.id,
            step_id=step.id,
            tool=step.tool,
            idempotency_key=step.idempotency_key,
            approval_request_id=order.approval_request_id,
            source=source,
            adapter=self._adapter_names.get(step.tool, step.tool),
            recorded_at=self._clock(),
        )

    async def _after_effect(self, order: WorkOrder, step: Step, to: WorkOrderStatus) -> WorkOrder:
        """Move on after the effect is on record. If the owner cancelled meanwhile, stop there."""
        try:
            verifying = await self._move(order, to)
        except OrchestratorError:
            return await self._require(order.id)
        return await self._verify_and_finish(verifying, step, reconciled=False)

    async def _verify_and_finish(
        self, order: WorkOrder, step: Step, *, reconciled: bool
    ) -> WorkOrder:
        try:
            verifier = self._verifiers.get(step.verifier)
        except UnknownVerifierError:
            return await self._move(order, S.FAILED, reason="unknown_verifier")
        try:
            result = await verifier.verify(
                work_order_id=order.id,
                idempotency_key=step.idempotency_key,
                expected=order.params,
            )
        except Exception as exc:  # boundary: a verifier that blows up proves nothing
            result = VerificationResult(
                work_order_id=order.id,
                verifier=step.verifier,
                status=VerificationStatus.INCONCLUSIVE,
                reason=type(exc).__name__,
                checked_at=self._clock(),
                evidence={},
            )
        stored = await self._store.add_verification(result)
        if not stored:
            return await self._require(order.id)  # no longer in a state that takes evidence
        if reconciled and result.status is VerificationStatus.PASSED:
            # The read-back found the task: record the action it proves, once.
            await self._store.add_receipt(self._receipt(order, step, "reconciled"))
        target = {
            VerificationStatus.PASSED: S.COMPLETED,
            VerificationStatus.FAILED: S.FAILED,
            VerificationStatus.INCONCLUSIVE: S.NEEDS_RECONCILIATION,
        }[result.status]
        try:
            return await self._move(order, target, reason=result.reason)
        except OrchestratorError:
            return await self._require(order.id)  # cancelled while verifying
