"""notes.create: the first real tool. An internal write, idempotent on its key."""

from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Column, DateTime, Table, Text, UniqueConstraint, func, select
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine

from packages.core.db import metadata
from packages.tools.registry import RiskTier, ToolSpec

MAX_TITLE_LENGTH = 200
MAX_BODY_LENGTH = 10_000

notes_table = Table(
    "notes",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("title", Text, nullable=False),
    Column("body", Text, nullable=False),
    Column("idempotency_key", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    UniqueConstraint("idempotency_key", name="uq_notes_idempotency_key"),
)


class NoteCreateArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=MAX_TITLE_LENGTH)
    body: str = Field(default="", max_length=MAX_BODY_LENGTH)


NOTES_CREATE = ToolSpec(
    name="notes.create",
    description="Save a note in the local database. Nothing leaves this machine.",
    risk_tier=RiskTier.WRITE_INTERNAL,
    args_model=NoteCreateArgs,
)


class IdempotencyConflictError(RuntimeError):
    """The idempotency key was already used for a different note."""


class NotesCreateHandler:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def __call__(self, arguments: BaseModel, idempotency_key: str | None) -> dict[str, Any]:
        if idempotency_key is None:
            raise ValueError("notes.create needs an idempotency key")
        note = NoteCreateArgs.model_validate(arguments.model_dump())
        note_id = uuid4()
        insert = (
            pg_insert(notes_table)
            .values(id=note_id, title=note.title, body=note.body, idempotency_key=idempotency_key)
            .on_conflict_do_nothing(constraint="uq_notes_idempotency_key")
        )
        existing = select(notes_table.c.id, notes_table.c.title, notes_table.c.body).where(
            notes_table.c.idempotency_key == idempotency_key
        )
        async with self._engine.begin() as connection:
            if (await connection.execute(insert)).rowcount == 1:
                return {"note_id": str(note_id), "created": True}
            row = (await connection.execute(existing)).one()
        if (row.title, row.body) != (note.title, note.body):
            raise IdempotencyConflictError("idempotency key already used for a different note")
        return {"note_id": str(row.id), "created": False}
