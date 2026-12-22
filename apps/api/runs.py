"""Owner-only HTTP endpoints for skills and runs.

The API starts, watches and cancels runs; it never executes a skill itself. A separate worker
claims queued runs and runs them through RunService, the same path schedules will use.
"""

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict

from apps.api.auth import Budget, OwnerAccess
from apps.api.session import small_int
from packages.core.clock import utc_now
from packages.runs.models import TERMINAL, ArtifactRecord, RunEvent, RunRecord, RunStore
from packages.runs.service import InvalidRunInputError, RunService, UnknownSkillError
from packages.runtime.local_models import ChoiceUnavailable, LocalModel, ModelCatalog
from packages.runtime.provider import STAGES, Stage
from packages.runtime.router import Selection, WorkerState, cache_worker_probe
from packages.skills.paths import PathDeniedError, resolve_within
from packages.skills.registry import SkillRegistry

DEFAULT_LIMIT = 50
WORKER_PROBE_SECONDS = 5.0  # how long a worker-running answer is reused
MAX_LIMIT = 100
HEARTBEAT_SECONDS = 15.0


class CreateRun(BaseModel):
    model_config = ConfigDict(extra="forbid")

    skill_id: str
    input: dict[str, Any]


class SkillView(BaseModel):
    id: str
    version: str
    description: str
    risk_tier: str
    approval_required: bool
    timeout_seconds: int
    schedulable: bool
    manifest_hash: str
    input_schema: dict[str, Any]


class RunDetail(BaseModel):
    run: RunRecord
    artifacts: list[ArtifactRecord]


class ProviderStatus(BaseModel):
    provider: str
    is_model: bool
    reason: str
    worker: WorkerState  # only a worker moves a run out of `queued`; "unknown" when it cannot tell


def _frame(event: RunEvent) -> str:
    data = {
        "seq": event.seq,
        "kind": event.kind.value,
        "source": event.source.value,
        "payload": event.payload,
        "at": event.at.isoformat(),
    }
    return f"id: {event.seq}\nevent: {event.kind.value}\ndata: {json.dumps(data)}\n\n"


def build_runs_router(
    *,
    access: OwnerAccess,
    service: RunService,
    store: RunStore,
    registry: SkillRegistry,
    artifact_root: Path,
    select_provider: Callable[[], Awaitable[Selection]],
    repo_roots: Sequence[Path] = (),
    clock: Callable[[], datetime] = utc_now,
    poll_seconds: float = 0.5,
    worker_state: Callable[[], Awaitable[WorkerState]] | None = None,
    catalog: ModelCatalog | None = None,
    pinned: bool = False,
) -> APIRouter:
    guard = access.guard(Budget.RUN)
    state_of_worker = worker_state or cache_worker_probe(
        store.worker_lock_held, ttl_seconds=WORKER_PROBE_SECONDS
    )
    router = APIRouter(tags=["runs"], dependencies=[Depends(guard)])

    async def require_run(run_id: UUID) -> RunRecord:
        run = await store.get(run_id)
        if run is None:
            raise HTTPException(404, "unknown_run")
        return run

    @router.get("/skills")
    async def list_skills() -> list[SkillView]:
        return [
            SkillView(
                id=s.manifest.id,
                version=s.manifest.version,
                description=s.manifest.description,
                risk_tier=s.manifest.risk_tier.value,
                approval_required=s.manifest.approval_required,
                timeout_seconds=s.manifest.timeout_seconds,
                schedulable=s.manifest.schedulable,
                manifest_hash=s.manifest.manifest_hash,
                input_schema=s.manifest.input_model.model_json_schema(),
            )
            for s in registry.all()
        ]

    @router.get("/roots")
    async def list_roots() -> dict[str, list[str]]:
        """The folders skills may read (REPO_ROOTS), so a client can offer real ones.

        Owner-only like every route here. Folders that no longer exist are left out.
        """
        return {"roots": [str(p.resolve()) for p in repo_roots if p.is_dir()]}

    @router.get("/status")
    async def provider_status() -> ProviderStatus:
        selection = await select_provider()
        try:
            worker = await state_of_worker()
        except Exception:  # an injected check that raises: say "unknown", never fail the status
            worker = "unknown"
        return ProviderStatus(
            provider=selection.provider.name,
            is_model=selection.provider.is_model,
            reason=selection.reason,
            worker=worker,
        )

    class ModelsView(BaseModel):
        detected: list[LocalModel]
        selected: LocalModel | None
        pinned: bool  # OLLAMA_MODEL is set: "Automatic" uses it
        stages: dict[Stage, LocalModel | None]  # None: the stage follows the app-wide choice

    if catalog is not None:
        models: ModelCatalog = catalog

        async def models_view() -> ModelsView:
            detected = await models.detect()

            def installed(stage: Stage | None = None) -> LocalModel | None:
                picked = models.read_choice(stage)
                return picked if picked in detected else None

            return ModelsView(
                detected=detected,
                selected=installed(),
                pinned=pinned,
                stages={stage: installed(stage) for stage in STAGES},
            )

        @router.get("/models")
        async def list_models() -> ModelsView:
            """The model servers found on this machine and the owner's pick. Names only."""
            return await models_view()

        @router.put("/models/selection")
        async def choose_model(body: LocalModel, stage: Stage | None = None) -> ModelsView:
            if body not in await models.detect():  # only what is installed right now
                raise HTTPException(422, "unknown_model")
            try:
                models.write_choice(body, stage)
            except ChoiceUnavailable:
                raise HTTPException(503, "choice_unavailable") from None
            return await models_view()

        @router.delete("/models/selection")
        async def clear_model(stage: Stage | None = None) -> ModelsView:
            models.clear_choice(stage)
            return await models_view()

    @router.post("/runs", status_code=202)
    async def create_run(body: CreateRun) -> RunRecord:
        try:
            return await service.start(body.skill_id, body.input, requested_by="owner")
        except UnknownSkillError:
            raise HTTPException(404, "unknown_skill") from None
        except InvalidRunInputError:
            raise HTTPException(422, "invalid_input") from None

    @router.get("/runs")
    async def list_runs(
        limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    ) -> list[RunRecord]:
        return await store.list_recent(limit)

    @router.post("/runs/stop-all")
    async def stop_all() -> dict[str, int]:
        return {"stopped": await store.cancel_all(clock())}

    @router.get("/runs/{run_id}")
    async def get_run(run_id: UUID) -> RunDetail:
        run = await require_run(run_id)
        return RunDetail(run=run, artifacts=await store.list_artifacts(run_id))

    @router.post("/runs/{run_id}/cancel")
    async def cancel_run(run_id: UUID) -> RunRecord:
        cancelled = await store.request_cancel(run_id, clock())
        if cancelled is None:
            raise HTTPException(404, "unknown_run")
        return cancelled

    @router.get("/runs/{run_id}/events")
    async def run_events(
        run_id: UUID,
        request: Request,
        after: Annotated[int, Query(ge=0)] = 0,
        last_event_id: Annotated[str | None, Header()] = None,
    ) -> StreamingResponse:
        await require_run(run_id)
        resume = after
        resumed = small_int(last_event_id) if last_event_id is not None else None
        if resumed is not None:
            resume = max(resume, resumed)

        async def stream() -> AsyncIterator[str]:
            last = resume
            quiet = 0.0
            while True:
                # Status first: events are written before a run turns terminal, so a terminal
                # run with nothing newer to send has really sent everything.
                run = await store.get(run_id)
                events = await store.events_after(run_id, last)
                for event in events:
                    yield _frame(event)
                    last = event.seq
                if run is None or (run.status in TERMINAL and not events):
                    yield "event: end\ndata: {}\n\n"
                    return
                if await request.is_disconnected():
                    return
                quiet = 0.0 if events else quiet + poll_seconds
                if quiet >= HEARTBEAT_SECONDS:
                    quiet = 0.0
                    yield ": keepalive\n\n"
                await asyncio.sleep(poll_seconds)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @router.get("/artifacts/{artifact_id}")
    async def get_artifact(artifact_id: UUID) -> Response:
        artifact = await store.get_artifact(artifact_id)
        if artifact is None:
            raise HTTPException(404, "unknown_artifact")
        try:
            path = resolve_within(artifact_root / artifact.relpath, [artifact_root])
        except PathDeniedError:
            raise HTTPException(404, "unknown_artifact") from None
        data = await asyncio.to_thread(path.read_bytes)
        if sha256(data).hexdigest() != artifact.sha256:
            raise HTTPException(409, "artifact_modified")
        # Always text/plain + nosniff: report text may echo repo-authored content.
        return Response(
            data,
            media_type="text/plain; charset=utf-8",
            headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
        )

    return router
