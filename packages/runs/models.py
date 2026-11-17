from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"


TERMINAL = frozenset({RunStatus.SUCCEEDED, RunStatus.FAILED, RunStatus.CANCELLED})
ACTIVE = frozenset({RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.CANCELLING})
# Claimed by a worker: only these can finish. AWAITING_APPROVAL is deliberately not here.
STARTED = frozenset({RunStatus.RUNNING, RunStatus.CANCELLING})
# Where a cancel request moves a run. Stores apply it atomically (never read then write).
CANCEL_TO: Mapping[RunStatus, RunStatus] = MappingProxyType(
    {RunStatus.QUEUED: RunStatus.CANCELLED, RunStatus.RUNNING: RunStatus.CANCELLING}
)


class EventKind(StrEnum):
    STATUS = "status"
    COMMENTARY = "commentary"
    ARTIFACT = "artifact"
    ERROR = "error"


class EventSource(StrEnum):
    SYSTEM = "system"  # authoritative: written by application code
    MODEL = "model"  # commentary from a model, shown but never trusted


class NewRun(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: UUID
    skill_id: str
    skill_version: str
    manifest_hash: str
    input: dict[str, Any]
    requested_by: str
    created_at: datetime
    parent_run_id: UUID | None = None  # set only by RunService when a skill starts a sub-agent


class RunRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: UUID
    skill_id: str
    skill_version: str
    manifest_hash: str
    input: dict[str, Any]
    requested_by: str
    parent_run_id: UUID | None = None
    status: RunStatus
    provider: str | None = None
    model: str | None = None
    routing_reason: str | None = None
    usage: dict[str, Any] | None = None
    error_type: str | None = None
    cancel_requested: bool = False
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class RunEvent(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: UUID
    seq: int
    kind: EventKind
    source: EventSource
    payload: dict[str, Any]
    at: datetime


class ArtifactRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: UUID
    run_id: UUID
    relpath: str
    sha256: str
    media_type: str
    size_bytes: int
    created_at: datetime


class RunStore(Protocol):
    async def create(self, run: NewRun) -> RunRecord: ...

    async def get(self, run_id: UUID) -> RunRecord | None: ...

    async def list_recent(self, limit: int = 50) -> list[RunRecord]: ...

    async def list_started(self) -> list[RunRecord]:
        """Runs a worker has taken and not finished: running or cancelling."""
        ...

    async def acquire_worker_lock(self) -> Callable[[], Awaitable[None]] | None:
        """Take the one-worker lock, or None if another worker holds it. Call the result to release.

        Startup recovery fails every run left started, which is only right if no other worker is
        alive, so a worker must hold this lock before it recovers or claims anything.
        """
        ...

    async def worker_lock_held(self) -> bool:
        """Whether a worker holds the one-worker lock right now, i.e. one is running.

        Read-only: it never takes the lock, not even for an instant, so a worker that is starting
        cannot lose the lock to this check.
        """
        ...

    async def claim_next(self, now: datetime) -> RunRecord | None:
        """Oldest queued top-level run -> running, or None. Safe against concurrent workers.

        Child runs (those with a parent) are never taken here: only the parent's own worker
        starts them, with `claim`.
        """
        ...

    async def claim(self, run_id: UUID, now: datetime) -> RunRecord | None:
        """Move this one queued run to running, or None if it is not queued."""
        ...

    async def set_routing(
        self, run_id: UUID, *, provider: str, model: str | None, routing_reason: str
    ) -> None: ...

    async def append_event(
        self,
        run_id: UUID,
        *,
        kind: EventKind,
        source: EventSource,
        payload: dict[str, Any],
        at: datetime,
    ) -> RunEvent: ...

    async def events_after(
        self, run_id: UUID, after_seq: int = 0, limit: int = 500
    ) -> list[RunEvent]: ...

    async def finish(
        self,
        run_id: UUID,
        *,
        status: RunStatus,
        now: datetime,
        usage: dict[str, Any] | None = None,
        error_type: str | None = None,
    ) -> bool:
        """running|cancelling -> succeeded|failed|cancelled. False if the run was not active."""
        ...

    async def request_cancel(self, run_id: UUID, now: datetime) -> RunRecord | None:
        """queued -> cancelled; running -> cancelling; terminal runs are returned unchanged."""
        ...

    async def cancel_all(self, now: datetime) -> int:
        """Emergency stop. Returns how many active runs were cancelled or asked to stop."""
        ...

    async def add_artifact(self, artifact: ArtifactRecord) -> None: ...

    async def list_artifacts(self, run_id: UUID) -> list[ArtifactRecord]: ...

    async def get_artifact(self, artifact_id: UUID) -> ArtifactRecord | None: ...
