from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from packages.runtime.provider import ModelProvider, Usage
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


def _ignore_usage(usage: Usage) -> None:
    return None


async def _no_spawn(skill_id: str, raw_input: dict[str, Any]) -> BaseModel:
    raise SpawnDeniedError(skill_id)


@dataclass(frozen=True)
class SkillContext:
    roots: tuple[Path, ...]  # the only places a skill may read; see resolve_within
    provider: ModelProvider
    on_text: Callable[[str], Awaitable[None]]  # live model commentary for the run's event stream
    record_usage: Callable[[Usage], None] = field(default=_ignore_usage)
    # Start a sub-agent: a registered skill the manifest names in `spawns`, run as a child run and
    # awaited. Only RunService supplies a working one; by default nothing can be spawned.
    spawn: Callable[[str, dict[str, Any]], Awaitable[BaseModel]] = field(default=_no_spawn)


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
