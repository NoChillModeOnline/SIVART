"""The work-order pipeline against real Postgres, as the least-privilege app role."""

import asyncio
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta
from itertools import product
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from apps.api.main import create_app
from packages.core.clock import utc_now
from packages.core.settings import Settings
from packages.orchestrator.intake import build_signal
from packages.orchestrator.models import (
    ActionReceipt,
    EventKind,
    Plan,
    WorkOrder,
    WorkOrderStatus,
    WorkOrderType,
)
from packages.orchestrator.planner import plan_signal
from packages.orchestrator.service import OrchestratorError, OrchestratorService
from packages.orchestrator.sql import SqlWorkOrderStore
from packages.orchestrator.transitions import TRANSITIONS, can_transition
from packages.policy.db import APP_ROLE
from packages.policy.engine import PolicyEngine
from packages.policy.executor import Executor, ToolHandler
from packages.policy.gate import ActionGate
from packages.policy.seal import ActionSealer
from packages.policy.sql import SqlApprovalStore, SqlAuditLog
from packages.tools.fake_tasks import (
    FAKE_TASKS_CREATE,
    FakeTaskConflictError,
    FakeTasksCreateHandler,
    SqlFakeTaskAdapter,
)
from packages.tools.registry import ToolRegistry
from packages.verification.create_task import CreateTaskVerifier
from packages.verification.models import VerificationResult, VerificationStatus
from packages.verification.registry import VerifierRegistry

pytestmark = pytest.mark.integration

S = WorkOrderStatus
OWNER = "travis"
TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
async def app_engine(migrated_database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(
        migrated_database_url, connect_args={"server_settings": {"role": APP_ROLE}}
    )
    yield engine
    await engine.dispose()


@pytest.fixture
async def owner_engine(migrated_database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(migrated_database_url)
    yield engine
    await engine.dispose()


class CrashAfterWriteStore(SqlWorkOrderStore):
    """The process dies after the adapter wrote the task and before the receipt is stored."""

    def __init__(self, engine: AsyncEngine) -> None:
        super().__init__(engine)
        self.crash = True

    async def add_receipt(self, receipt: ActionReceipt) -> bool:
        if self.crash:
            self.crash = False
            raise RuntimeError("process died")
        return await super().add_receipt(receipt)


@dataclass
class Stack:
    service: OrchestratorService
    gate: ActionGate
    tasks: SqlFakeTaskAdapter
    handler_calls: list[str]
    engine: AsyncEngine

    async def task_rows(self, key: str) -> int:
        async with self.engine.connect() as connection:
            count = await connection.execute(
                text("SELECT count(*) FROM fake_tasks WHERE idempotency_key = :k"), {"k": key}
            )
            return int(count.scalar_one())

    async def key_of(self, work_order_id: UUID) -> str:
        async with self.engine.connect() as connection:
            row = await connection.execute(
                text("SELECT idempotency_key FROM work_order_steps WHERE work_order_id = :i"),
                {"i": work_order_id},
            )
            return str(row.scalar_one())

    async def submit_and_approve(self) -> UUID:
        order, _ = await self.service.submit_signal(f"add task: {uuid4().hex}")
        assert order.approval_request_id is not None
        await self.gate.decide(order.approval_request_id, approver=OWNER, approve=True)
        return order.id


def build_stack(engine: AsyncEngine, store: SqlWorkOrderStore | None = None) -> Stack:
    approvals, audit, sealer = SqlApprovalStore(engine), SqlAuditLog(engine), ActionSealer()
    gate = ActionGate(
        engine=PolicyEngine(ToolRegistry([FAKE_TASKS_CREATE])),
        approvals=approvals,
        audit=audit,
        owner_id=OWNER,
        sealer=sealer,
    )
    tasks, calls = SqlFakeTaskAdapter(engine), list[str]()
    inner = FakeTasksCreateHandler(tasks)

    async def counted(arguments: object, key: str | None) -> dict[str, object]:
        calls.append(key or "")
        return await inner(arguments, key)  # type: ignore[arg-type]

    handlers: dict[str, ToolHandler] = {FAKE_TASKS_CREATE.name: counted}  # type: ignore[dict-item]
    executor = Executor(handlers=handlers, sealer=sealer, audit=audit, on_abort=gate.mark_failed)
    service = OrchestratorService(
        store=store or SqlWorkOrderStore(engine),
        gate=gate,
        executor=executor,
        approvals=approvals,
        verifiers=VerifierRegistry({"create_task": CreateTaskVerifier(tasks)}),
        owner_id=OWNER,
        running_lease=timedelta(0),
    )
    return Stack(service, gate, tasks, calls, engine)


# ---- the fake adapter -------------------------------------------------------------------------


async def test_one_idempotency_key_creates_exactly_one_task(app_engine: AsyncEngine) -> None:
    adapter, key = SqlFakeTaskAdapter(app_engine), uuid4().hex

    created = await asyncio.gather(
        *(adapter.create(title="t", idempotency_key=key) for _ in range(5))
    )

    assert sorted(created) == [False, False, False, False, True]
    stack = build_stack(app_engine)
    assert await stack.task_rows(key) == 1
    with pytest.raises(FakeTaskConflictError):
        await adapter.create(title="different", idempotency_key=key)
    stored = await adapter.read_back(key)
    assert stored is not None
    assert stored.title == "t"
    assert await adapter.read_back(uuid4().hex) is None


# ---- the database enforces the state machine --------------------------------------------------


def _path_to(target: WorkOrderStatus) -> list[WorkOrderStatus]:
    """Shortest legal walk from `captured` to `target`."""
    queue = deque([[S.CAPTURED]])
    while queue:
        path = queue.popleft()
        if path[-1] is target:
            return path[1:]
        queue.extend([*path, nxt] for nxt in TRANSITIONS[path[-1]] if nxt not in path)
    raise AssertionError(target)


async def _verification(connection: AsyncConnection, order_id: UUID, status: str) -> None:
    await connection.execute(
        text(
            "INSERT INTO verification_results (work_order_id, verifier, status, reason, "
            "checked_at, evidence) VALUES (:i, 'create_task', :s, 'x', now(), '{}')"
        ),
        {"i": order_id, "s": status},
    )


async def _seed(
    connection: AsyncConnection, path: list[WorkOrderStatus], *, verified: bool = True
) -> UUID:
    signal_id, order_id = uuid4(), uuid4()
    await connection.execute(
        text(
            "INSERT INTO signals (id, source, text, dedupe_key, received_at) "
            "VALUES (:i, 'owner', 't', :k, now())"
        ),
        {"i": signal_id, "k": uuid4().hex},
    )
    await connection.execute(
        text(
            "INSERT INTO work_orders (id, signal_id, status, params, requested_by, created_at, "
            "updated_at) VALUES (:i, :s, 'captured', '{}', 'a', now(), now())"
        ),
        {"i": order_id, "s": signal_id},
    )
    if verified:  # `completed` needs a passed verification; the transition matrix is not about that
        await _verification(connection, order_id, "passed")
    for status in path:
        await connection.execute(
            text("UPDATE work_orders SET status = :s WHERE id = :i"),
            {"s": status.value, "i": order_id},
        )
    return order_id


async def test_database_trigger_matches_the_transition_table(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as connection:
        for source, target in product(S, S):
            outer = await connection.begin()
            order_id = await _seed(connection, [] if source is S.CAPTURED else _path_to(source))
            try:
                async with connection.begin_nested():
                    await connection.execute(
                        text("UPDATE work_orders SET status = :s WHERE id = :i"),
                        {"s": target.value, "i": order_id},
                    )
                allowed = True
            except DBAPIError as exc:
                if "illegal work order transition" not in str(exc):
                    raise
                allowed = False
            await outer.rollback()
            assert allowed is can_transition(source, target), (source, target)


async def _insert_work_order(engine: AsyncEngine, status: WorkOrderStatus) -> None:
    async with engine.begin() as connection:
        signal_id = uuid4()
        await connection.execute(
            text(
                "INSERT INTO signals (id, source, text, dedupe_key, received_at) "
                "VALUES (:i, 'owner', 't', :k, now())"
            ),
            {"i": signal_id, "k": uuid4().hex},
        )
        await connection.execute(
            text(
                "INSERT INTO work_orders (id, signal_id, status, params, requested_by, "
                "created_at, updated_at) VALUES (:i, :s, :st, '{}', 'a', now(), now())"
            ),
            {"i": uuid4(), "s": signal_id, "st": status.value},
        )


@pytest.mark.parametrize("status", [s for s in S if s is not S.CAPTURED])
async def test_work_orders_can_only_be_created_captured(
    app_engine: AsyncEngine, status: WorkOrderStatus
) -> None:
    with pytest.raises(DBAPIError, match="must be created as captured"):
        await _insert_work_order(app_engine, status)


async def test_app_role_cannot_make_an_illegal_transition(app_engine: AsyncEngine) -> None:
    async with app_engine.begin() as connection:
        order_id = await _seed(connection, [S.PLANNED, S.DENIED])

    with pytest.raises(DBAPIError, match="illegal work order transition"):
        async with app_engine.begin() as connection:
            await connection.execute(
                text("UPDATE work_orders SET status = 'ready' WHERE id = :i"), {"i": order_id}
            )


async def test_events_cannot_be_rewritten_even_by_the_owner(owner_engine: AsyncEngine) -> None:
    async with owner_engine.begin() as connection:
        order_id = await _seed(connection, [S.PLANNED])
        await connection.execute(
            text(
                "INSERT INTO work_order_events (work_order_id, seq, kind, detail, at) "
                "VALUES (:i, 1, 'status', '{}', now())"
            ),
            {"i": order_id},
        )
    with pytest.raises(DBAPIError, match="append-only"):
        async with owner_engine.begin() as connection:
            await connection.execute(
                text("UPDATE work_order_events SET reason = 'x' WHERE work_order_id = :i"),
                {"i": order_id},
            )
    with pytest.raises(DBAPIError, match="append-only"):
        async with owner_engine.begin() as connection:
            await connection.execute(text("TRUNCATE work_order_events"))


# ---- end to end as the app role ---------------------------------------------------------------


async def test_full_flow_as_the_app_role(app_engine: AsyncEngine) -> None:
    stack = build_stack(app_engine)
    order_id = await stack.submit_and_approve()

    done = await stack.service.execute(order_id)

    assert done.status is S.COMPLETED
    assert await stack.task_rows(await stack.key_of(order_id)) == 1
    bundle = await stack.service.bundle(order_id)
    assert bundle is not None
    assert bundle.receipt is not None
    assert bundle.verification is not None
    assert bundle.verification.status is VerificationStatus.PASSED
    assert [e.seq for e in bundle.events] == list(range(1, len(bundle.events) + 1))
    statuses = [e.to_status for e in bundle.events if e.kind is EventKind.STATUS]
    assert statuses == [
        S.CAPTURED, S.PLANNED, S.AWAITING_APPROVAL, S.READY, S.RUNNING, S.VERIFYING, S.COMPLETED
    ]  # fmt: skip


async def test_duplicate_signal_is_one_work_order_in_the_database(app_engine: AsyncEngine) -> None:
    stack = build_stack(app_engine)
    text_ = f"add task: {uuid4().hex}"

    results = await asyncio.gather(*(stack.service.submit_signal(text_) for _ in range(4)))

    assert len({order.id for order, _ in results}) == 1
    assert sorted(created for _, created in results) == [False, False, False, True]


async def test_crash_between_write_and_receipt_reconciles_by_read_back(
    app_engine: AsyncEngine,
) -> None:
    stack = build_stack(app_engine, CrashAfterWriteStore(app_engine))
    order_id = await stack.submit_and_approve()

    with pytest.raises(RuntimeError):
        await stack.service.execute(order_id)  # the task was written, the receipt was not

    key = await stack.key_of(order_id)
    assert await stack.task_rows(key) == 1
    assert await stack.service.bundle(order_id) is not None
    stuck = await stack.service.bundle(order_id)
    assert stuck is not None
    assert stuck.work_order.status is S.RUNNING
    assert stuck.receipt is None

    done = await stack.service.reconcile(order_id)

    assert done.status is S.COMPLETED
    assert await stack.task_rows(key) == 1  # exactly one task: nothing was resent
    assert len(stack.handler_calls) == 1
    bundle = await stack.service.bundle(order_id)
    assert bundle is not None
    assert bundle.receipt is not None
    assert bundle.receipt.source == "reconciled"
    assert bundle.verification is not None
    assert bundle.verification.status is VerificationStatus.PASSED
    statuses = [e.to_status for e in bundle.events if e.kind is EventKind.STATUS]
    assert statuses[-4:] == [S.RUNNING, S.NEEDS_RECONCILIATION, S.VERIFYING, S.COMPLETED]


async def test_sql_has_step_matches_a_planned_step_by_tool_and_key(app_engine: AsyncEngine) -> None:
    stack = build_stack(app_engine)
    order, _ = await stack.service.submit_signal(f"add task: {uuid4().hex}")
    key = await stack.key_of(order.id)
    store = SqlWorkOrderStore(app_engine)

    assert await store.has_step(FAKE_TASKS_CREATE.name, key)
    assert not await store.has_step(FAKE_TASKS_CREATE.name, uuid4().hex)
    assert not await store.has_step("notes.create", key)


async def test_denied_approval_never_reaches_the_adapter(app_engine: AsyncEngine) -> None:
    stack = build_stack(app_engine)
    order, _ = await stack.service.submit_signal(f"add task: {uuid4().hex}")
    assert order.approval_request_id is not None
    await stack.gate.decide(order.approval_request_id, approver=OWNER, approve=False)

    result = await stack.service.execute(order.id)

    assert result.status is S.DENIED
    assert await stack.task_rows(await stack.key_of(order.id)) == 0
    assert stack.handler_calls == []


# ---- through the real app ---------------------------------------------------------------------


async def test_the_real_app_runs_the_whole_slice(migrated_database_url: str) -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=migrated_database_url,
        owner_api_token=TOKEN,
        owner_id=OWNER,
        encryption_master_key=Fernet.generate_key().decode(),
    )
    app = create_app(settings, checks=[])

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            created = await client.post(
                "/signals", headers=AUTH, json={"text": f"add task: {uuid4().hex}"}
            )
            body = created.json()
            request_id = body["approval"]["request_id"]
            early = await client.post(f"/workorders/{body['id']}/execute", headers=AUTH)
            approved = await client.post(f"/approvals/{request_id}/approve", headers=AUTH)
            done = await client.post(f"/workorders/{body['id']}/execute", headers=AUTH)
            replay = await client.post(f"/workorders/{body['id']}/execute", headers=AUTH)
            fetched = await client.get(f"/workorders/{body['id']}", headers=AUTH)

    assert created.status_code == 201
    assert (early.status_code, early.json()["detail"]) == (409, "approval_pending")
    assert approved.status_code == 200
    assert done.status_code == 200
    assert done.json()["status"] == "completed"
    assert done.json()["verification"]["status"] == "passed"
    assert replay.status_code == 409
    assert fetched.json() == done.json()


async def test_generic_execute_route_cannot_spend_a_work_order_approval(
    migrated_database_url: str,
) -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=migrated_database_url,
        owner_api_token=TOKEN,
        owner_id=OWNER,
        encryption_master_key=Fernet.generate_key().decode(),
    )
    app = create_app(settings, checks=[])

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            body = (
                await client.post(
                    "/signals", headers=AUTH, json={"text": f"add task: {uuid4().hex}"}
                )
            ).json()
            request_id = body["approval"]["request_id"]
            await client.post(f"/approvals/{request_id}/approve", headers=AUTH)
            refused = await client.post(f"/approvals/{request_id}/execute", headers=AUTH)
            done = await client.post(f"/workorders/{body['id']}/execute", headers=AUTH)

    assert (refused.status_code, refused.json()["reason"]) == (409, "work_order_approval")
    assert done.json()["status"] == "completed"
    assert done.json()["receipt"] is not None


# ---- review fixes: concurrency, recovery, database rules --------------------------------------


async def test_two_simultaneous_executes_run_once_and_one_loses(app_engine: AsyncEngine) -> None:
    stack = build_stack(app_engine)
    order_id = await stack.submit_and_approve()

    results = await asyncio.gather(
        stack.service.execute(order_id), stack.service.execute(order_id), return_exceptions=True
    )

    losers = [r for r in results if isinstance(r, OrchestratorError)]
    winners = [r for r in results if not isinstance(r, BaseException)]
    assert (len(winners), len(losers)) == (1, 1)
    assert losers[0].code in {"conflict", "not_awaiting_approval"}
    assert winners[0].status is S.COMPLETED
    assert await stack.task_rows(await stack.key_of(order_id)) == 1
    assert len(stack.handler_calls) == 1
    async with app_engine.connect() as connection:
        receipts = await connection.execute(
            text("SELECT count(*) FROM receipts WHERE work_order_id = :i"), {"i": order_id}
        )
    assert receipts.scalar_one() == 1


class CrashOnVerificationStore(SqlWorkOrderStore):
    def __init__(self, engine: AsyncEngine) -> None:
        super().__init__(engine)
        self.crash = True

    async def add_verification(self, result: VerificationResult) -> bool:
        if self.crash:
            self.crash = False
            raise RuntimeError("process died")
        return await super().add_verification(result)


async def test_crash_while_verifying_recovers_by_reconcile(app_engine: AsyncEngine) -> None:
    stack = build_stack(app_engine, CrashOnVerificationStore(app_engine))
    order_id = await stack.submit_and_approve()
    with pytest.raises(RuntimeError):
        await stack.service.execute(order_id)
    stuck = await stack.service.bundle(order_id)
    assert stuck is not None
    assert stuck.work_order.status is S.VERIFYING

    done = await stack.service.reconcile(order_id)

    assert done.status is S.COMPLETED
    assert len(stack.handler_calls) == 1
    assert await stack.task_rows(await stack.key_of(order_id)) == 1


async def test_duplicate_submit_after_an_interrupted_intake_creates_one_approval(
    app_engine: AsyncEngine,
) -> None:
    class Crashy(SqlWorkOrderStore):
        crash = True

        async def transition(self, work_order_id: UUID, **kwargs: Any) -> WorkOrder | None:
            if self.crash and kwargs["to"] is S.AWAITING_APPROVAL:
                self.crash = False
                raise RuntimeError("process died")
            return await super().transition(work_order_id, **kwargs)

    stack = build_stack(app_engine, Crashy(app_engine))
    text_ = f"add task: {uuid4().hex}"
    with pytest.raises(RuntimeError):
        await stack.service.submit_signal(text_)

    order, created = await stack.service.submit_signal(text_)

    assert (order.status, created) == (S.AWAITING_APPROVAL, False)
    async with app_engine.connect() as connection:
        count = await connection.execute(
            text("SELECT count(*) FROM approvals WHERE id = :i"),
            {"i": order.approval_request_id},
        )
        total = await connection.execute(
            text("SELECT count(*) FROM approvals WHERE idempotency_key = :k"),
            {"k": await stack.key_of(order.id)},
        )
    assert (count.scalar_one(), total.scalar_one()) == (1, 1)


async def test_evidence_is_refused_unless_the_action_is_in_flight(app_engine: AsyncEngine) -> None:
    store = SqlWorkOrderStore(app_engine)
    stack = build_stack(app_engine, store)
    order, _ = await stack.service.submit_signal(f"add task: {uuid4().hex}")  # awaiting approval
    step = (await store.steps(order.id))[0]
    receipt = ActionReceipt(
        id=uuid4(),
        work_order_id=order.id,
        step_id=step.id,
        tool=step.tool,
        idempotency_key=step.idempotency_key,
        approval_request_id=order.approval_request_id,
        source="executor",
        adapter="fake",
        recorded_at=order.created_at,
    )
    result = VerificationResult(
        work_order_id=order.id,
        verifier="create_task",
        status=VerificationStatus.PASSED,
        reason="ok",
        checked_at=order.created_at,
        evidence={},
    )
    before = len(await store.events(order.id))

    assert await store.add_receipt(receipt) is False
    assert await store.add_verification(result) is False
    assert len(await store.events(order.id)) == before
    assert await store.receipt(order.id) is None


async def test_completed_requires_a_passed_verification_row(app_engine: AsyncEngine) -> None:
    for results in ([], ["failed", "inconclusive"]):
        async with app_engine.begin() as connection:
            order_id = await _seed(connection, _path_to(S.VERIFYING), verified=False)
            for status in results:
                await _verification(connection, order_id, status)
        with pytest.raises(DBAPIError, match="without a passed verification"):
            async with app_engine.begin() as connection:
                await connection.execute(
                    text("UPDATE work_orders SET status = 'completed' WHERE id = :i"),
                    {"i": order_id},
                )
    async with app_engine.begin() as connection:
        order_id = await _seed(connection, _path_to(S.VERIFYING), verified=False)
        await _verification(connection, order_id, "failed")
        await _verification(connection, order_id, "passed")
        await connection.execute(
            text("UPDATE work_orders SET status = 'completed' WHERE id = :i"), {"i": order_id}
        )


async def test_approval_request_id_can_only_change_from_null(app_engine: AsyncEngine) -> None:
    async with app_engine.begin() as connection:
        order_id = await _seed(connection, [S.PLANNED])
        await connection.execute(
            text(
                "UPDATE work_orders SET status = 'awaiting_approval', "
                "approval_request_id = :a WHERE id = :i"
            ),
            {"a": uuid4(), "i": order_id},
        )
    for value in (uuid4(), None):
        with pytest.raises(DBAPIError, match="can only be set once"):
            async with app_engine.begin() as connection:
                await connection.execute(
                    text(
                        "UPDATE work_orders SET status = 'ready', approval_request_id = :a "
                        "WHERE id = :i"
                    ),
                    {"a": value, "i": order_id},
                )


async def test_a_create_note_order_is_stored_and_the_type_check_still_refuses_others(
    app_engine: AsyncEngine, owner_engine: AsyncEngine
) -> None:
    now = utc_now()
    order_id = uuid4()
    signal = build_signal(f"add note: {uuid4().hex} | body", dedupe_key=None, now=now)
    plan = plan_signal(signal, order_id, now, notes_enabled=True)
    assert isinstance(plan, Plan)
    order = WorkOrder(
        id=order_id,
        signal_id=signal.id,
        type=plan.type,
        status=S.CAPTURED,
        params=plan.params,
        requested_by=OWNER,
        created_at=now,
        updated_at=now,
    )
    stored, created = await SqlWorkOrderStore(app_engine).create(signal, order)
    assert created
    assert stored.type is WorkOrderType.CREATE_NOTE
    assert stored.params == plan.params

    # The type check still refuses a type outside the closed set (inserted by the table owner, so
    # only the constraint, not a privilege, can be what refuses it).
    other = uuid4()
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO signals (id, source, text, dedupe_key, received_at) "
                "VALUES (:s, 'owner', 'x', :k, now())"
            ),
            {"s": other, "k": uuid4().hex},
        )
        with pytest.raises(DBAPIError) as refused:
            await connection.execute(
                text(
                    "INSERT INTO work_orders (id, signal_id, type, status, params, requested_by, "
                    "created_at, updated_at) VALUES (:i, :s, 'send_email', 'captured', "
                    "'{}'::jsonb, 'o', now(), now())"
                ),
                {"i": uuid4(), "s": other},
            )
    assert "ck_work_orders_type" in str(refused.value)
