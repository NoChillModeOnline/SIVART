"""fake.tasks.create: a FAKE, demo-only external-effect tool for tests and the Phase 1 GUI.

Nothing here talks to a real task system. The "external" effect is a row in the local `fake_tasks`
table, so the full path (gate, approval, executor, receipt, independent read-back) can be exercised
offline. The adapter's `read_back` is deliberately a separate method from `create`: verifiers call
it and never trust what `create` or the executor returned.
"""

from typing import Any, Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Column, DateTime, Table, Text, UniqueConstraint, func, select
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine

from packages.core.db import metadata
from packages.tools.registry import RiskTier, ToolSpec

ADAPTER_NAME = "fake"
MAX_TITLE_LENGTH = 200

fake_tasks_table = Table(
    "fake_tasks",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("title", Text, nullable=False),
    Column("idempotency_key", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    UniqueConstraint("idempotency_key", name="uq_fake_tasks_idempotency_key"),
)


class FakeTaskCreateArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")  # no idempotency key: it comes from code

    title: str = Field(min_length=1, max_length=MAX_TITLE_LENGTH)


FAKE_TASKS_CREATE = ToolSpec(
    name="fake.tasks.create",
    description=(
        "FAKE demo-only task creation for tests and the Phase 1 GUI. "
        "Writes a row to a local table; no real task system is touched."
    ),
    risk_tier=RiskTier.EXTERNAL_EFFECT,
    args_model=FakeTaskCreateArgs,
)


class TaskRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    title: str
    idempotency_key: str


class FakeTaskConflictError(RuntimeError):
    """The idempotency key was already used for a different task."""


class TaskReader(Protocol):
    async def read_back(self, idempotency_key: str) -> TaskRecord | None:
        """What is actually stored for this key. The only thing a verifier may believe."""
        ...


class TaskAdapter(TaskReader, Protocol):
    async def create(self, *, title: str, idempotency_key: str) -> bool:
        """Store the task. True if this call created it, False if the key already had it."""
        ...


class InMemoryFakeTaskAdapter:
    def __init__(self) -> None:
        self.rows: dict[str, TaskRecord] = {}

    async def create(self, *, title: str, idempotency_key: str) -> bool:
        existing = self.rows.get(idempotency_key)
        if existing is not None:
            if existing.title != title:
                raise FakeTaskConflictError("idempotency key already used for a different task")
            return False
        self.rows[idempotency_key] = TaskRecord(title=title, idempotency_key=idempotency_key)
        return True

    async def read_back(self, idempotency_key: str) -> TaskRecord | None:
        return self.rows.get(idempotency_key)


class SqlFakeTaskAdapter:
    """UNIQUE(idempotency_key) makes a retried write a no-op, whatever the caller does."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def create(self, *, title: str, idempotency_key: str) -> bool:
        insert = (
            pg_insert(fake_tasks_table)
            .values(id=uuid4(), title=title, idempotency_key=idempotency_key)
            .on_conflict_do_nothing(constraint="uq_fake_tasks_idempotency_key")
        )
        async with self._engine.begin() as connection:
            if (await connection.execute(insert)).rowcount == 1:
                return True
        stored = await self.read_back(idempotency_key)
        if stored is None or stored.title != title:
            raise FakeTaskConflictError("idempotency key already used for a different task")
        return False

    async def read_back(self, idempotency_key: str) -> TaskRecord | None:
        statement = select(fake_tasks_table.c.title).where(
            fake_tasks_table.c.idempotency_key == idempotency_key
        )
        async with self._engine.connect() as connection:
            title = (await connection.execute(statement)).scalar_one_or_none()
        return None if title is None else TaskRecord(title=title, idempotency_key=idempotency_key)


class FakeTasksCreateHandler:
    """Idempotent on the key. The output says it is fake; it is a claim, never proof."""

    def __init__(self, adapter: TaskAdapter) -> None:
        self._adapter = adapter

    async def __call__(self, arguments: BaseModel, idempotency_key: str | None) -> dict[str, Any]:
        if idempotency_key is None:
            raise ValueError("fake.tasks.create needs an idempotency key")
        args = FakeTaskCreateArgs.model_validate(arguments.model_dump())
        created = await self._adapter.create(title=args.title, idempotency_key=idempotency_key)
        return {"adapter": ADAPTER_NAME, "demo_only": True, "created": created}
