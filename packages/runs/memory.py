"""In-memory RunStore for unit tests and single-process use. Same contract as the SQL store."""

from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any
from uuid import UUID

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
from packages.runs.proposals import OPEN_STATUSES, TRANSITIONS, Proposal, ProposalStatus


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

    async def worker_lock_held(self) -> bool:
        return self._worker_locked

    async def list_started(self) -> list[RunRecord]:
        return [r for r in self._runs.values() if r.status in STARTED]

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
        if run is None or run.status not in STARTED:
            return False
        self._runs[run_id] = run.model_copy(
            update={"status": status, "finished_at": now, "usage": usage, "error_type": error_type}
        )
        return True

    async def request_cancel(self, run_id: UUID, now: datetime) -> RunRecord | None:
        run = self._runs.get(run_id)
        if run is None:
            return None
        target = CANCEL_TO.get(run.status)
        if target is not None:
            update: dict[str, Any] = {"status": target, "cancel_requested": True}
            if target in TERMINAL:
                update["finished_at"] = now
            run = run.model_copy(update=update)
        self._runs[run_id] = run
        return run

    async def cancel_all(self, now: datetime) -> int:
        stopped = 0
        for run_id, run in list(self._runs.items()):
            if run.status in CANCEL_TO:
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


class InMemoryProposalStore:
    """In-memory ProposalStore. Same contract as SqlProposalStore, triggers included."""

    def __init__(self) -> None:
        self._proposals: dict[UUID, Proposal] = {}

    async def add(self, proposal: Proposal) -> bool:
        if proposal.status is not ProposalStatus.HELD:
            raise ValueError("proposals are created held")
        if await self.find_by_key(proposal.tool, proposal.idempotency_key) is not None:
            return False
        self._proposals[proposal.id] = proposal
        return True

    async def get(self, proposal_id: UUID) -> Proposal | None:
        return self._proposals.get(proposal_id)

    async def find_by_key(self, tool: str, idempotency_key: str) -> Proposal | None:
        for proposal in self._proposals.values():
            if proposal.tool == tool and proposal.idempotency_key == idempotency_key:
                return proposal
        return None

    async def list_proposals(
        self, *, status: ProposalStatus | None = None, limit: int = 50
    ) -> list[Proposal]:
        found = [p for p in self._proposals.values() if status is None or p.status is status]
        found.sort(key=lambda p: (p.created_at, str(p.id)), reverse=True)
        return found[:limit]

    def _settle(self, matches: list[Proposal], status: ProposalStatus, now: datetime) -> int:
        for proposal in matches:
            update: dict[str, Any] = {"status": status}
            if status not in OPEN_STATUSES:
                update |= {"decided_at": now, "sealed_arguments": None}
            self._proposals[proposal.id] = proposal.model_copy(update=update)
        return len(matches)

    async def release_held(self, root_run_id: UUID, now: datetime) -> int:
        matches = [
            p
            for p in self._proposals.values()
            if p.status is ProposalStatus.HELD and p.root_run_id == root_run_id
        ]
        return self._settle(matches, ProposalStatus.PROPOSED, now)

    async def withdraw_held(self, run_id: UUID, now: datetime) -> int:
        matches = [
            p
            for p in self._proposals.values()
            if p.status is ProposalStatus.HELD and run_id in (p.run_id, p.root_run_id)
        ]
        return self._settle(matches, ProposalStatus.WITHDRAWN, now)

    async def transition(self, updated: Proposal, *, expected: ProposalStatus) -> bool:
        stored = self._proposals.get(updated.id)
        if stored is None or stored.status is not expected:
            return False
        if (stored.status, updated.status) not in TRANSITIONS:
            raise ValueError("illegal proposal transition")
        if stored.approval_request_id is not None:
            raise ValueError("approval_request_id can only be set once")
        if updated.status not in OPEN_STATUSES:
            updated = updated.model_copy(update={"sealed_arguments": None})
        self._proposals[updated.id] = updated
        return True

    async def expire_due(self, now: datetime) -> int:
        due = [
            p for p in self._proposals.values() if p.status in OPEN_STATUSES and now > p.expires_at
        ]
        return self._settle(due, ProposalStatus.EXPIRED, now)
