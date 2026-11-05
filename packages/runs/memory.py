"""In-memory RunStore for unit tests and single-process use. Same contract as the SQL store."""

from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any
from uuid import UUID

from packages.runs.models import (
    ACTIVE,
    TERMINAL,
    ArtifactRecord,
    EventKind,
    EventSource,
    NewRun,
    RunEvent,
    RunRecord,
    RunStatus,
)


class InMemoryRunStore:
    def __init__(self) -> None:
        self._runs: dict[UUID, RunRecord] = {}
        self._events: dict[UUID, list[RunEvent]] = {}
        self._artifacts: dict[UUID, ArtifactRecord] = {}
        self._worker_locked = False

    async def create(self, run: NewRun) -> RunRecord:
        record = RunRecord(**run.model_dump(), status=RunStatus.QUEUED)
        self._runs[run.id] = record
        # The queued event is part of creation, so a worker claiming at once cannot get seq 1.
        self._events[run.id] = [
            RunEvent(
                run_id=run.id,
                seq=1,
                kind=EventKind.STATUS,
                source=EventSource.SYSTEM,
                payload={"status": "queued"},
                at=run.created_at,
            )
        ]
        return record

    async def get(self, run_id: UUID) -> RunRecord | None:
        return self._runs.get(run_id)

    async def list_recent(self, limit: int = 50) -> list[RunRecord]:
        ordered = sorted(self._runs.values(), key=lambda r: r.created_at, reverse=True)
        return ordered[:limit]

    async def acquire_worker_lock(self) -> Callable[[], Awaitable[None]] | None:
        if self._worker_locked:
            return None
        self._worker_locked = True

        async def release() -> None:
            self._worker_locked = False

        return release

    async def list_started(self) -> list[RunRecord]:
        started = {RunStatus.RUNNING, RunStatus.CANCELLING}
        return [r for r in self._runs.values() if r.status in started]

    async def claim_next(self, now: datetime) -> RunRecord | None:
        queued = [
            r
            for r in self._runs.values()
            if r.status is RunStatus.QUEUED and r.parent_run_id is None
        ]
        if not queued:
            return None
        oldest = min(queued, key=lambda r: r.created_at)
        claimed = oldest.model_copy(update={"status": RunStatus.RUNNING, "started_at": now})
        self._runs[oldest.id] = claimed
        return claimed

    async def claim(self, run_id: UUID, now: datetime) -> RunRecord | None:
        run = self._runs.get(run_id)
        if run is None or run.status is not RunStatus.QUEUED:
            return None
        claimed = run.model_copy(update={"status": RunStatus.RUNNING, "started_at": now})
        self._runs[run_id] = claimed
        return claimed

    async def set_routing(
        self, run_id: UUID, *, provider: str, model: str | None, routing_reason: str
    ) -> None:
        run = self._runs[run_id]
        self._runs[run_id] = run.model_copy(
            update={"provider": provider, "model": model, "routing_reason": routing_reason}
        )

    async def append_event(
        self,
        run_id: UUID,
        *,
        kind: EventKind,
        source: EventSource,
        payload: dict[str, Any],
        at: datetime,
    ) -> RunEvent:
        events = self._events[run_id]
        event = RunEvent(
            run_id=run_id, seq=len(events) + 1, kind=kind, source=source, payload=payload, at=at
        )
        events.append(event)
        return event

    async def events_after(
        self, run_id: UUID, after_seq: int = 0, limit: int = 500
    ) -> list[RunEvent]:
        return [e for e in self._events.get(run_id, []) if e.seq > after_seq][:limit]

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
        run = self._runs.get(run_id)
        if run is None or run.status not in {RunStatus.RUNNING, RunStatus.CANCELLING}:
            return False
        self._runs[run_id] = run.model_copy(
            update={"status": status, "finished_at": now, "usage": usage, "error_type": error_type}
        )
        return True

    async def request_cancel(self, run_id: UUID, now: datetime) -> RunRecord | None:
        run = self._runs.get(run_id)
        if run is None:
            return None
        if run.status is RunStatus.QUEUED:
            run = run.model_copy(
                update={
                    "status": RunStatus.CANCELLED,
                    "cancel_requested": True,
                    "finished_at": now,
                }
            )
        elif run.status is RunStatus.RUNNING:
            run = run.model_copy(update={"status": RunStatus.CANCELLING, "cancel_requested": True})
        self._runs[run_id] = run
        return run

    async def cancel_all(self, now: datetime) -> int:
        stopped = 0
        for run_id, run in list(self._runs.items()):
            if run.status in ACTIVE and run.status is not RunStatus.CANCELLING:
                await self.request_cancel(run_id, now)
                stopped += 1
        return stopped

    async def add_artifact(self, artifact: ArtifactRecord) -> None:
        self._artifacts[artifact.id] = artifact

    async def list_artifacts(self, run_id: UUID) -> list[ArtifactRecord]:
        found = [a for a in self._artifacts.values() if a.run_id == run_id]
        return sorted(found, key=lambda a: a.created_at)

    async def get_artifact(self, artifact_id: UUID) -> ArtifactRecord | None:
        return self._artifacts.get(artifact_id)
