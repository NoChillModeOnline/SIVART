"""The one execution path for skills. The GUI, and later schedules, both go through here.

Everything a run records is written by this code. Model output reaches the event stream only as
commentary tagged `model`; failures are recorded as a reason code and an exception type, never
the exception message, a path or a prompt.
"""

import asyncio
import contextlib
import hashlib
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import structlog
from pydantic import BaseModel, ValidationError

from packages.runs.models import (
    ArtifactRecord,
    EventKind,
    EventSource,
    NewRun,
    RunRecord,
    RunStatus,
    RunStore,
)
from packages.runs.proposals import ProposalSink
from packages.runtime.nomodel import NoModelProvider
from packages.runtime.provider import ModelProvider, Stage, StageState, Usage
from packages.runtime.router import Selection
from packages.skills.collector import CollectorError
from packages.skills.paths import PathDeniedError
from packages.skills.registry import (
    ChildRunFailed,
    ProposalRef,
    ProposalUnavailableError,
    ProposeDeniedError,
    RegisteredSkill,
    SkillContext,
    SkillRegistry,
    SpawnDeniedError,
)

log = structlog.get_logger(__name__)

# A parent may start at most this many sub-agents in one run (children never start any).
MAX_CHILDREN_PER_RUN = 4
# A run (parent or child) may park at most this many tool calls for the owner.
MAX_PROPOSALS_PER_RUN = 3


class UnknownSkillError(LookupError):
    """No skill is registered under that id."""


class InvalidRunInputError(ValueError):
    """The run input does not match the skill's input model."""


class _Cancelled(Exception):
    pass


def _reason_for(exc: BaseException) -> tuple[str, str]:
    """(reason code, exception type). Never the message: it may hold paths or secrets."""
    if isinstance(exc, PathDeniedError):
        return "path_denied", type(exc).__name__
    if isinstance(exc, CollectorError):
        return exc.reason, type(exc).__name__
    if isinstance(exc, ValidationError | InvalidRunInputError):
        return "invalid_input", type(exc).__name__
    if isinstance(exc, SpawnDeniedError):
        return "spawn_denied", type(exc).__name__
    if isinstance(exc, ChildRunFailed):
        return "child_failed", type(exc).__name__
    if isinstance(exc, ProposeDeniedError):
        return "propose_denied", type(exc).__name__
    if isinstance(exc, ProposalUnavailableError):
        return "proposal_unavailable", type(exc).__name__
    if isinstance(exc, TimeoutError):
        return "timeout", type(exc).__name__
    return "internal_error", type(exc).__name__


def _usage_dict(recorded: list[Usage]) -> dict[str, Any]:
    if not recorded:
        return {"measured": False, "note": "no model used"}
    # One entry per model call: totals are only honest if every call was measured.
    if not all(u.measured for u in recorded):
        return {"measured": False, "note": "a model was used but its usage was not measured"}
    billed = [u.billed_usd for u in recorded]
    return {
        "input_tokens": sum(u.input_tokens or 0 for u in recorded),
        "output_tokens": sum(u.output_tokens or 0 for u in recorded),
        "measured": True,
        "billed_usd": None if None in billed else sum(b for b in billed if b is not None),
    }


async def _no_stage_pick(stage: Stage) -> ModelProvider | None:
    return None


class RunService:
    def __init__(
        self,
        *,
        store: RunStore,
        registry: SkillRegistry,
        roots: tuple[Path, ...],
        artifact_root: Path,
        clock: Callable[[], datetime],
        select_provider: Callable[[], Awaitable[Selection]],
        poll_seconds: float = 0.2,
        proposals: ProposalSink | None = None,
        stage_provider: Callable[[Stage], Awaitable[ModelProvider | None]] = _no_stage_pick,
    ) -> None:
        self._store = store
        self._registry = registry
        self._roots = roots
        self._artifact_root = artifact_root
        self._clock = clock
        self._select = select_provider
        self._stage_provider = stage_provider
        self._poll = poll_seconds
        # None: nothing can be proposed (no store, or no encryption key to keep arguments safe).
        self._proposals = proposals

    async def start(
        self, skill_id: str, raw_input: dict[str, Any], *, requested_by: str
    ) -> RunRecord:
        skill = self._registry.get(skill_id)
        if skill is None:
            raise UnknownSkillError(skill_id)
        try:
            validated = skill.manifest.input_model.model_validate(raw_input)
        except ValidationError:
            raise InvalidRunInputError(skill_id) from None
        run = await self._store.create(
            NewRun(
                id=uuid4(),
                skill_id=skill.manifest.id,
                skill_version=skill.manifest.version,
                manifest_hash=skill.manifest.manifest_hash,
                input=validated.model_dump(),
                requested_by=requested_by,
                created_at=self._clock(),
            )
        )
        return run

    async def execute(self, run: RunRecord) -> None:
        """Run a claimed (status running) run to a terminal state. Never raises for run failures."""
        await self._execute(run)

    async def _execute(self, run: RunRecord) -> BaseModel | None:
        """`execute`, returning the skill's output when the run succeeded and None otherwise."""
        await self._status(run.id, "running")
        recorded: list[Usage] = []
        spawned: list[UUID] = []
        proposed: list[UUID] = []
        try:
            skill = self._registry.get(run.skill_id)
            if skill is None or skill.manifest.manifest_hash != run.manifest_hash:
                await self._fail(run.id, "manifest_changed", "ManifestChanged", recorded)
                return None
            selection = (
                await self._select()
                if skill.manifest.uses_model
                else Selection(NoModelProvider(), "model_not_used")
            )
            await self._store.set_routing(
                run.id,
                provider=selection.provider.name,
                model=getattr(selection.provider, "model", None),
                routing_reason=selection.reason,
            )
            await self._event(
                run.id,
                EventKind.STATUS,
                {
                    "status": "routed",
                    "provider": selection.provider.name,
                    "reason": selection.reason,
                },
            )

            async def on_text(chunk: str) -> None:
                await self._event(run.id, EventKind.COMMENTARY, {"text": chunk}, EventSource.MODEL)

            async def on_stage(stage: Stage, state: StageState, model: str | None) -> None:
                await self._event(
                    run.id,
                    EventKind.STATUS,
                    {"status": "stage", "stage": stage, "state": state, "model": model},
                )

            parent_skill: RegisteredSkill = skill

            async def spawn(skill_id: str, raw_input: dict[str, Any]) -> BaseModel:
                return await self._run_child(run, parent_skill, skill_id, raw_input, spawned)

            async def propose(tool: str, arguments: dict[str, Any]) -> ProposalRef:
                return await self._propose(run, parent_skill, tool, arguments, proposed)

            ctx = SkillContext(
                roots=self._roots,
                provider=selection.provider,
                on_text=on_text,
                record_usage=recorded.append,
                spawn=spawn,
                propose=propose,
                on_stage=on_stage,
                stage_provider=self._stage_provider,
            )
            args = skill.manifest.input_model.model_validate(run.input)
            output = await self._run_handler(
                run.id, skill.handler(args, ctx), skill.manifest.timeout_seconds
            )
            await self._save_artifacts(
                run.id, output, skill.render(output) if skill.render is not None else None
            )
            if run.parent_run_id is None:
                # Only a top-level success shows its tree's proposals to the owner.
                await self._release(run.id)
        except _Cancelled:
            await self._withdraw(run.id)
            await self._status(run.id, "cancelled")
            await self._store.finish(
                run.id, status=RunStatus.CANCELLED, now=self._clock(), usage=_usage_dict(recorded)
            )
            return None
        except Exception as exc:
            reason, error_type = _reason_for(exc)
            log.warning("run.failed", run_id=str(run.id), reason=reason, error_type=error_type)
            await self._withdraw(run.id)
            await self._fail(run.id, reason, error_type, recorded)
            return None
        await self._status(run.id, "succeeded")
        await self._store.finish(
            run.id, status=RunStatus.SUCCEEDED, now=self._clock(), usage=_usage_dict(recorded)
        )
        return output

    async def _run_child(
        self,
        parent: RunRecord,
        parent_skill: RegisteredSkill,
        skill_id: str,
        raw_input: dict[str, Any],
        spawned: list[UUID],
    ) -> BaseModel:
        """Start a sub-agent: a registered skill the parent's manifest names, as a child run.

        The child runs inline, inside the parent's own execution, because the one worker is busy
        with the parent and a queued child would never be claimed. Code decides what may spawn:
        the parent's manifest, one level deep, a few children, and never a skill that needs
        approval. Anything else is a reason code, not a run.
        """
        if (
            parent.parent_run_id is not None
            or skill_id not in parent_skill.manifest.spawns
            or len(spawned) >= MAX_CHILDREN_PER_RUN
        ):
            raise SpawnDeniedError(skill_id)
        child_skill = self._registry.get(skill_id)
        if child_skill is None or child_skill.manifest.approval_required:
            raise SpawnDeniedError(skill_id)
        try:
            validated = child_skill.manifest.input_model.model_validate(raw_input)
        except ValidationError:
            raise InvalidRunInputError(skill_id) from None
        # Reserve the slot before the first await: a skill that spawns concurrently must not pass
        # the limit check several times before any child is stored.
        child_id = uuid4()
        spawned.append(child_id)
        try:
            created = await self._store.create(
                NewRun(
                    id=child_id,
                    skill_id=child_skill.manifest.id,
                    skill_version=child_skill.manifest.version,
                    manifest_hash=child_skill.manifest.manifest_hash,
                    input=validated.model_dump(),
                    requested_by=f"run:{parent.id}",
                    parent_run_id=parent.id,
                    created_at=self._clock(),
                )
            )
        except BaseException:
            spawned.remove(child_id)  # nothing was stored, so the slot is free again
            raise
        child = await self._store.claim(created.id, self._clock())
        if child is None:  # nothing else may claim a child, so this is a store fault
            raise ChildRunFailed("not_started")
        await self._event(
            parent.id,
            EventKind.STATUS,
            {"status": "child_started", "child_run_id": str(child.id), "skill_id": skill_id},
        )
        try:
            output = await self._execute(child)
        except asyncio.CancelledError:
            # The parent was cancelled or timed out while the child ran: end the child too, so it is
            # not left 'running' until the next worker start.
            await asyncio.shield(self._cancel_child(parent.id, child.id))
            raise
        final = await self._store.get(child.id)
        status = "unknown" if final is None else final.status.value
        await self._child_finished(parent.id, child.id, status)
        if output is None:
            raise ChildRunFailed(status)
        return output

    async def _propose(
        self,
        run: RunRecord,
        skill: RegisteredSkill,
        tool: str,
        arguments: dict[str, Any],
        proposed: list[UUID],
    ) -> ProposalRef:
        """Park a tool call for the owner. The sink can only store it; it never authorizes.

        Code decides what may be proposed: the tool must be in the manifest's `proposes`, and a run
        may park a few at most. The proposal stays `held` until the top-level run succeeds.
        """
        if tool not in skill.manifest.proposes or len(proposed) >= MAX_PROPOSALS_PER_RUN:
            raise ProposeDeniedError(tool)
        if self._proposals is None:
            raise ProposalUnavailableError("proposals_unavailable")
        slot = uuid4()  # reserved before the first await, as for children
        proposed.append(slot)
        try:
            proposal = await self._proposals.park(
                run_id=run.id,
                root_run_id=run.parent_run_id or run.id,
                tool=tool,
                arguments=arguments,
            )
        except BaseException:
            proposed.remove(slot)
            raise
        await self._event(
            run.id,
            EventKind.STATUS,
            {"status": "proposal_held", "proposal_id": str(proposal.id), "tool": proposal.tool},
        )
        return ProposalRef(id=proposal.id, tool=proposal.tool)

    async def _release(self, root_run_id: UUID) -> None:
        if self._proposals is None:
            return
        count = await self._proposals.release(root_run_id)
        if count:
            await self._event(
                root_run_id, EventKind.STATUS, {"status": "proposals_released", "count": count}
            )

    async def _withdraw(self, run_id: UUID) -> None:
        """Withdraw the held proposals of a run that will not succeed (its tree, if top-level).

        Never raises: the run's own failure must still be recorded. A proposal left held by a
        store error is never shown, and expires with its ciphertext at the end of its lifetime.
        """
        if self._proposals is None:
            return
        try:
            count = await self._proposals.withdraw(run_id)
            if count:
                await self._event(
                    run_id, EventKind.STATUS, {"status": "proposals_withdrawn", "count": count}
                )
        except Exception as exc:  # boundary: the type only
            log.warning("run.withdraw_failed", run_id=str(run_id), error_type=type(exc).__name__)

    async def _cancel_child(self, parent_id: UUID, child_id: UUID) -> None:
        await self._withdraw(child_id)
        await self._status(child_id, "cancelled")
        await self._store.finish(
            child_id, status=RunStatus.CANCELLED, now=self._clock(), usage=_usage_dict([])
        )
        await self._child_finished(parent_id, child_id, RunStatus.CANCELLED.value)

    async def _child_finished(self, parent_id: UUID, child_id: UUID, status: str) -> None:
        await self._event(
            parent_id,
            EventKind.STATUS,
            {"status": "child_finished", "child_run_id": str(child_id), "child_status": status},
        )

    async def recover_orphans(self) -> int:
        """Fail runs a dead worker left started. Call once at worker start, before claiming work.

        One worker runs at a time, so anything still started at startup has no live owner. Events
        are written before the run turns terminal, as in `execute`, so streams end cleanly.
        """
        orphans = await self._store.list_started()
        for run in orphans:
            await self._withdraw(run.id)
            await self._fail(run.id, "worker_restarted", "WorkerRestarted", [])
        return len(orphans)

    async def _run_handler(
        self, run_id: UUID, handler: Awaitable[BaseModel], limit_seconds: int
    ) -> BaseModel:
        task = asyncio.ensure_future(handler)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + limit_seconds
        try:
            while True:
                done, _ = await asyncio.wait({task}, timeout=self._poll)
                if done:
                    return task.result()
                current = await self._store.get(run_id)
                if current is not None and current.cancel_requested:
                    raise _Cancelled
                if loop.time() >= deadline:
                    raise TimeoutError
        finally:
            # Any exit (a store error included) must not leave the skill running unwatched.
            if not task.done():
                await self._stop(task)

    @staticmethod
    async def _stop(task: "asyncio.Future[BaseModel]") -> None:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    async def _fail(
        self, run_id: UUID, reason: str, error_type: str, recorded: list[Usage]
    ) -> None:
        await self._event(run_id, EventKind.ERROR, {"reason": reason})
        await self._status(run_id, "failed")
        await self._store.finish(
            run_id,
            status=RunStatus.FAILED,
            now=self._clock(),
            usage=_usage_dict(recorded),
            error_type=error_type,
        )

    async def _save_artifacts(self, run_id: UUID, output: BaseModel, markdown: str | None) -> None:
        files: list[tuple[str, str, bytes]] = []
        if markdown is not None:
            files.append(("report.md", "text/markdown", markdown.encode("utf-8")))
        files.append(("report.json", "application/json", output.model_dump_json(indent=2).encode()))
        directory = self._artifact_root / str(run_id)
        await asyncio.to_thread(directory.mkdir, parents=True, exist_ok=True)
        for name, media_type, data in files:
            await asyncio.to_thread((directory / name).write_bytes, data)
            artifact = ArtifactRecord(
                id=uuid4(),
                run_id=run_id,
                relpath=f"{run_id}/{name}",
                sha256=hashlib.sha256(data).hexdigest(),
                media_type=media_type,
                size_bytes=len(data),
                created_at=self._clock(),
            )
            await self._store.add_artifact(artifact)
            await self._event(
                run_id,
                EventKind.ARTIFACT,
                {
                    "artifact_id": str(artifact.id),
                    "relpath": artifact.relpath,
                    "sha256": artifact.sha256,
                },
            )

    async def _status(self, run_id: UUID, status: str) -> None:
        await self._event(run_id, EventKind.STATUS, {"status": status})

    async def _event(
        self,
        run_id: UUID,
        kind: EventKind,
        payload: dict[str, Any],
        source: EventSource = EventSource.SYSTEM,
    ) -> None:
        await self._store.append_event(
            run_id, kind=kind, source=source, payload=payload, at=self._clock()
        )
