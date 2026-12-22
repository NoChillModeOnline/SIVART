from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from packages.runtime.provider import ModelProvider, Stage, StageState, Usage
from packages.skills.manifest import SkillManifest


class DuplicateSkillError(ValueError):
    """A skill id was registered twice."""


class SpawnDeniedError(RuntimeError):
    """A skill asked to start a sub-agent it may not start. Only a reason code is recorded."""


class ChildRunFailed(Exception):
    """A sub-agent did not succeed. `status` is the child's final status (failed, cancelled...)."""

    def __init__(self, status: str) -> None:
        super().__init__(status)
        self.status = status


class ProposeDeniedError(RuntimeError):
    """A skill asked to propose a tool call its manifest does not allow, or one that is not a call
    the owner approves (wrong tool, bad arguments, too many). A code bug: the run fails."""


class ProposalUnavailableError(RuntimeError):
    """Proposals cannot be parked here right now: no vault, no encryption key, no store.

    Not a bug in the skill, so a skill may catch it and degrade. `reason` is a reason code.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class ProposalRef(BaseModel):
    """What a skill learns about a proposal it made. Never an AuthorizedAction, never arguments."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: UUID
    tool: str
    # held: waiting for the top-level run to succeed, then it is shown to the owner.
    status: Literal["held"] = "held"


def _ignore_usage(usage: Usage) -> None:
    return None


async def _ignore_stage(stage: Stage, state: StageState, model: str | None) -> None:
    return None


async def _no_stage_provider(stage: Stage) -> ModelProvider | None:
    return None


async def _no_spawn(skill_id: str, raw_input: dict[str, Any]) -> BaseModel:
    raise SpawnDeniedError(skill_id)


async def _no_propose(tool: str, arguments: dict[str, Any]) -> ProposalRef:
    raise ProposeDeniedError(tool)


@dataclass(frozen=True)
class SkillContext:
    roots: tuple[Path, ...]  # the only places a skill may read; see resolve_within
    provider: ModelProvider
    on_text: Callable[[str], Awaitable[None]]  # live model commentary for the run's event stream
    record_usage: Callable[[Usage], None] = field(default=_ignore_usage)
    # Report progress through one of the four stages, and the model doing it.
    on_stage: Callable[[Stage, StageState, str | None], Awaitable[None]] = field(
        default=_ignore_stage
    )
    # The owner's own model for a stage, or None to use `provider`.
    stage_provider: Callable[[Stage], Awaitable[ModelProvider | None]] = field(
        default=_no_stage_provider
    )
    # Start a sub-agent: a registered skill the manifest names in `spawns`, run as a child run and
    # awaited. Only RunService supplies a working one; by default nothing can be spawned.
    spawn: Callable[[str, dict[str, Any]], Awaitable[BaseModel]] = field(default=_no_spawn)
    # Park a tool call for the owner's approval: a tool the manifest names in `proposes`. Returns a
    # reference only; nothing runs until the owner approves. By default nothing can be proposed.
    propose: Callable[[str, dict[str, Any]], Awaitable[ProposalRef]] = field(default=_no_propose)


SkillHandler = Callable[[BaseModel, SkillContext], Awaitable[BaseModel]]
SkillRenderer = Callable[[BaseModel], str]  # output -> Markdown artifact


@dataclass(frozen=True)
class RegisteredSkill:
    manifest: SkillManifest
    handler: SkillHandler
    render: SkillRenderer | None = None


class SkillRegistry:
    def __init__(self) -> None:
        self._skills: dict[str, RegisteredSkill] = {}

    def register(
        self, manifest: SkillManifest, handler: SkillHandler, render: SkillRenderer | None = None
    ) -> None:
        if manifest.id in self._skills:
            raise DuplicateSkillError(f"skill already registered: {manifest.id}")
        self._skills[manifest.id] = RegisteredSkill(manifest, handler, render)

    def get(self, skill_id: str) -> RegisteredSkill | None:
        return self._skills.get(skill_id)

    def all(self) -> list[RegisteredSkill]:
        return [self._skills[k] for k in sorted(self._skills)]
