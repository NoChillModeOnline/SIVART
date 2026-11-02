from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel

from packages.runtime.provider import ModelProvider, Usage
from packages.skills.manifest import SkillManifest


class DuplicateSkillError(ValueError):
    """A skill id was registered twice."""


def _ignore_usage(usage: Usage) -> None:
    return None


@dataclass(frozen=True)
class SkillContext:
    roots: tuple[Path, ...]  # the only places a skill may read; see resolve_within
    provider: ModelProvider
    on_text: Callable[[str], Awaitable[None]]  # live model commentary for the run's event stream
    record_usage: Callable[[Usage], None] = field(default=_ignore_usage)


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
