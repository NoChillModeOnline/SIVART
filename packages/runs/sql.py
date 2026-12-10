"""Postgres-backed RunStore. Each call runs in its own short transaction."""

from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine

from packages.runs.db import artifacts_table, run_events_table, run_proposals_table, runs_table
from packages.runs.models import (
    CANCEL_TO,
    STARTED,
    TERMINAL,
    ArtifactRecord,
    EventKind,
    EventSource,
    NewRun,
    RunEvent,
    RunRecord,
    RunStatus,
)
from packages.runs.proposals import OPEN_STATUSES, Proposal, ProposalStatus

# The one-worker lock's key, written once. A key is a bigint that Postgres shows in `pg_locks` as
# two 32-bit halves (classid is the high half, objid the low half, objsubid 1 for a bigint key).
_WORKER_KEY = "hashtext('sivart-worker')"
_TRY_LOCK = f"SELECT pg_try_advisory_lock({_WORKER_KEY})"
_UNLOCK = f"SELECT pg_advisory_unlock({_WORKER_KEY})"
# Read-only: it looks at the lock table and never takes the lock, so a worker that is starting
# cannot lose the lock to this check (a try-lock then unlock probe could make it exit).
_LOCK_HELD = f"""
SELECT EXISTS (
    SELECT 1 FROM pg_locks
    WHERE locktype = 'advisory' AND granted AND objsubid = 1
      AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
      AND classid::bigint = (({_WORKER_KEY}::bigint >> 32) & 4294967295)
      AND objid::bigint = ({_WORKER_KEY}::bigint & 4294967295)
)
"""  # noqa: S608 - a constant, no input


def _cancel_values(target: RunStatus, now: datetime) -> dict[str, Any]:
    values: dict[str, Any] = {"status": target.value, "cancel_requested": True}
    if target in TERMINAL:
        values["finished_at"] = now
    return values


class SqlRunStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def create(self, run: NewRun) -> RunRecord:
        values = {**run.model_dump(), "status": RunStatus.QUEUED.value}
        queued = RunEvent(
            run_id=run.id,
            seq=1,
            kind=EventKind.STATUS,
            source=EventSource.SYSTEM,
            payload={"status": "queued"},
            at=run.created_at,
        )
        event_values = {
            **queued.model_dump(),
            "kind": queued.kind.value,
            "source": EventSource.SYSTEM.value,
        }
        # One transaction: a worker that claims the run at once cannot append 'running' as seq 1.
        async with self._engine.begin() as connection:
            await connection.execute(insert(runs_table).values(**values))
            await connection.execute(insert(run_events_table).values(**event_values))
        return RunRecord(**run.model_dump(), status=RunStatus.QUEUED)

    async def get(self, run_id: UUID) -> RunRecord | None:
        async with self._engine.connect() as connection:
            row = (
                (await connection.execute(select(runs_table).where(runs_table.c.id == run_id)))
                .mappings()
                .first()
            )
        return None if row is None else RunRecord.model_validate(dict(row))

    async def list_recent(self, limit: int = 50) -> list[RunRecord]:
        statement = select(runs_table).order_by(runs_table.c.created_at.desc()).limit(limit)
        async with self._engine.connect() as connection:
            rows = (await connection.execute(statement)).mappings().all()
        return [RunRecord.model_validate(dict(row)) for row in rows]

    async def acquire_worker_lock(self) -> Callable[[], Awaitable[None]] | None:
        """An advisory lock lives as long as its connection, so one is kept open until release."""
        connection = await self._engine.connect()
        taken = (await connection.execute(text(_TRY_LOCK))).scalar_one()
        await connection.commit()  # end the transaction; the session-level lock stays
        if not taken:
            await connection.close()
            return None

        async def release() -> None:
            try:
                await connection.execute(text(_UNLOCK))
                await connection.commit()
            finally:
                await connection.close()

        return release

    async def worker_lock_held(self) -> bool:
        async with self._engine.connect() as connection:
            return bool((await connection.execute(text(_LOCK_HELD))).scalar_one())

    async def list_started(self) -> list[RunRecord]:
        statement = select(runs_table).where(runs_table.c.status.in_(STARTED))
        async with self._engine.connect() as connection:
            rows = (await connection.execute(statement)).mappings().all()
        return [RunRecord.model_validate(dict(row)) for row in rows]

    async def claim_next(self, now: datetime) -> RunRecord | None:
        """One UPDATE over a SKIP LOCKED subquery: concurrent workers never claim the same run."""
        oldest = (
            select(runs_table.c.id)
            .where(runs_table.c.status == RunStatus.QUEUED.value)
            .where(runs_table.c.parent_run_id.is_(None))  # children start only through `claim`
            .order_by(runs_table.c.created_at, runs_table.c.id)
            .limit(1)
            .with_for_update(skip_locked=True)
            .scalar_subquery()
        )
        statement = (
            update(runs_table)
            .where(runs_table.c.id == oldest)
            .values(status=RunStatus.RUNNING.value, started_at=now)
            .returning(runs_table)
        )
        async with self._engine.begin() as connection:
            row = (await connection.execute(statement)).mappings().first()
        return None if row is None else RunRecord.model_validate(dict(row))

    async def claim(self, run_id: UUID, now: datetime) -> RunRecord | None:
        statement = (
            update(runs_table)
            .where(runs_table.c.id == run_id, runs_table.c.status == RunStatus.QUEUED.value)
            .values(status=RunStatus.RUNNING.value, started_at=now)
            .returning(runs_table)
        )
        async with self._engine.begin() as connection:
            row = (await connection.execute(statement)).mappings().first()
        return None if row is None else RunRecord.model_validate(dict(row))

    async def set_routing(
        self, run_id: UUID, *, provider: str, model: str | None, routing_reason: str
    ) -> None:
        statement = (
            update(runs_table)
            .where(runs_table.c.id == run_id)
            .values(provider=provider, model=model, routing_reason=routing_reason)
        )
        async with self._engine.begin() as connection:
            await connection.execute(statement)

    async def append_event(
        self,
        run_id: UUID,
        *,
        kind: EventKind,
        source: EventSource,
        payload: dict[str, Any],
        at: datetime,
    ) -> RunEvent:
        async with self._engine.begin() as connection:
            # Serialise writers per run so `seq` is gapless without retries.
            await connection.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": str(run_id)}
            )
            last = (
                await connection.execute(
                    select(func.coalesce(func.max(run_events_table.c.seq), 0)).where(
                        run_events_table.c.run_id == run_id
                    )
                )
            ).scalar_one()
            event = RunEvent(
                run_id=run_id, seq=last + 1, kind=kind, source=source, payload=payload, at=at
            )
            values = {**event.model_dump(), "kind": kind.value, "source": source.value}
            await connection.execute(insert(run_events_table).values(**values))
        return event

    async def events_after(
        self, run_id: UUID, after_seq: int = 0, limit: int = 500
    ) -> list[RunEvent]:
        columns = [c for c in run_events_table.c if c.name != "id"]  # id is storage-only
        statement = (
            select(*columns)
            .where(run_events_table.c.run_id == run_id)
            .where(run_events_table.c.seq > after_seq)
            .order_by(run_events_table.c.seq)
            .limit(limit)
        )
        async with self._engine.connect() as connection:
            rows = (await connection.execute(statement)).mappings().all()
        return [RunEvent.model_validate(dict(row)) for row in rows]

    async def finish(
        self,
        run_id: UUID,
        *,
        status: RunStatus,
        now: datetime,
        usage: dict[str, Any] | None = None,
        error_type: str | None = None,
    ) -> bool:
        if status not in TERMINAL:
            raise ValueError("finish needs a terminal status")
        statement = (
            update(runs_table)
            .where(runs_table.c.id == run_id)
            .where(runs_table.c.status.in_(STARTED))
            .values(status=status.value, finished_at=now, usage=usage, error_type=error_type)
        )
        async with self._engine.begin() as connection:
            result = await connection.execute(statement)
        return result.rowcount == 1

    async def request_cancel(self, run_id: UUID, now: datetime) -> RunRecord | None:
        async with self._engine.begin() as connection:
            for current, target in CANCEL_TO.items():
                changed = (
                    (
                        await connection.execute(
                            update(runs_table)
                            .where(runs_table.c.id == run_id)
                            .where(runs_table.c.status == current.value)
                            .values(**_cancel_values(target, now))
                            .returning(runs_table)
                        )
                    )
                    .mappings()
                    .first()
                )
                if changed is not None:
                    return RunRecord.model_validate(dict(changed))
        return await self.get(run_id)

    async def cancel_all(self, now: datetime) -> int:
        stopped = 0
        async with self._engine.begin() as connection:
            for current, target in CANCEL_TO.items():
                statement = (
                    update(runs_table)
                    .where(runs_table.c.status == current.value)
                    .values(**_cancel_values(target, now))
                )
                stopped += (await connection.execute(statement)).rowcount
        return stopped

    async def add_artifact(self, artifact: ArtifactRecord) -> None:
        async with self._engine.begin() as connection:
            await connection.execute(insert(artifacts_table).values(**artifact.model_dump()))

    async def list_artifacts(self, run_id: UUID) -> list[ArtifactRecord]:
        statement = (
            select(artifacts_table)
            .where(artifacts_table.c.run_id == run_id)
            .order_by(artifacts_table.c.created_at, artifacts_table.c.relpath)
        )
        async with self._engine.connect() as connection:
            rows = (await connection.execute(statement)).mappings().all()
        return [ArtifactRecord.model_validate(dict(row)) for row in rows]

    async def get_artifact(self, artifact_id: UUID) -> ArtifactRecord | None:
        statement = select(artifacts_table).where(artifacts_table.c.id == artifact_id)
        async with self._engine.connect() as connection:
            row = (await connection.execute(statement)).mappings().first()
        return None if row is None else ArtifactRecord.model_validate(dict(row))


def _proposal_values(proposal: Proposal) -> dict[str, Any]:
    values = proposal.model_dump(mode="python")
    values["status"] = proposal.status.value
    values["hidden_fields"] = list(proposal.hidden_fields)
    values["sealed_arguments"] = proposal.sealed_arguments  # excluded from model_dump by design
    return values


class SqlProposalStore:
    """Postgres-backed ProposalStore. The table's trigger enforces transitions and drops the
    ciphertext of closed proposals (migration 0016)."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def add(self, proposal: Proposal) -> bool:
        statement = (
            pg_insert(run_proposals_table)
            .values(**_proposal_values(proposal))
            .on_conflict_do_nothing(index_elements=["tool", "idempotency_key"])
        )
        async with self._engine.begin() as connection:
            result = await connection.execute(statement)
        return result.rowcount == 1

    async def get(self, proposal_id: UUID) -> Proposal | None:
        return await self._fetch_one(run_proposals_table.c.id == proposal_id)

    async def find_by_key(self, tool: str, idempotency_key: str) -> Proposal | None:
        return await self._fetch_one(
            (run_proposals_table.c.tool == tool)
            & (run_proposals_table.c.idempotency_key == idempotency_key)
        )

    async def list_proposals(
        self, *, status: ProposalStatus | None = None, limit: int = 50
    ) -> list[Proposal]:
        statement = select(run_proposals_table)
        if status is not None:
            statement = statement.where(run_proposals_table.c.status == status.value)
        statement = statement.order_by(
            run_proposals_table.c.created_at.desc(), run_proposals_table.c.id.desc()
        ).limit(limit)
        async with self._engine.connect() as connection:
            rows = (await connection.execute(statement)).mappings().all()
        return [Proposal.model_validate(dict(row)) for row in rows]

    async def release_held(self, root_run_id: UUID, now: datetime) -> int:
        statement = (
            update(run_proposals_table)
            .where(run_proposals_table.c.status == ProposalStatus.HELD.value)
            .where(run_proposals_table.c.root_run_id == root_run_id)
            .values(status=ProposalStatus.PROPOSED.value)
        )
        return await self._count(statement)

    async def withdraw_held(self, run_id: UUID, now: datetime) -> int:
        statement = (
            update(run_proposals_table)
            .where(run_proposals_table.c.status == ProposalStatus.HELD.value)
            .where(
                (run_proposals_table.c.run_id == run_id)
                | (run_proposals_table.c.root_run_id == run_id)
            )
            .values(status=ProposalStatus.WITHDRAWN.value, decided_at=now)
        )
        return await self._count(statement)

    async def transition(self, updated: Proposal, *, expected: ProposalStatus) -> bool:
        """Compare-and-set in one UPDATE: exactly one concurrent caller can win a transition."""
        statement = (
            update(run_proposals_table)
            .where(run_proposals_table.c.id == updated.id)
            .where(run_proposals_table.c.status == expected.value)
            .values(
                status=updated.status.value,
                decided_at=updated.decided_at,
                approval_request_id=updated.approval_request_id,
            )
        )
        return await self._count(statement) == 1

    async def expire_due(self, now: datetime) -> int:
        statement = (
            update(run_proposals_table)
            .where(run_proposals_table.c.status.in_([s.value for s in OPEN_STATUSES]))
            .where(run_proposals_table.c.expires_at < now)
            .values(status=ProposalStatus.EXPIRED.value, decided_at=now)
        )
        return await self._count(statement)

    async def _count(self, statement: Any) -> int:
        async with self._engine.begin() as connection:
            result = await connection.execute(statement)
        return result.rowcount

    async def _fetch_one(self, condition: Any) -> Proposal | None:
        statement = select(run_proposals_table).where(condition).limit(1)
        async with self._engine.connect() as connection:
            row = (await connection.execute(statement)).mappings().first()
        return None if row is None else Proposal.model_validate(dict(row))
