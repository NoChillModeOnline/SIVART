from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel

from packages.runtime.provider import ModelProvider
from packages.skills.manifest import SkillManifest


class DuplicateSkillError(ValueError):
    """A skill id was registered twice."""


@dataclass(frozen=True)
class SkillContext:
    roots: tuple[Path, ...]  # the only places a skill may read; see resolve_within
    provider: ModelProvider
    on_text: Callable[[str], Awaitable[None]]  # live model commentary for the run's event stream


SkillHandler = Callable[[BaseModel, SkillContext], Awaitable[BaseModel]]


@dataclass(frozen=True)
class RegisteredSkill:
    manifest: SkillManifest
    handler: SkillHandler


class SkillRegistry:
    def __init__(self) -> None:
        self._skills: dict[str, RegisteredSkill] = {}

    def register(self, manifest: SkillManifest, handler: SkillHandler) -> None:
        if manifest.id in self._skills:
            raise DuplicateSkillError(f"skill already registered: {manifest.id}")
        self._skills[manifest.id] = RegisteredSkill(manifest, handler)

    def get(self, skill_id: str) -> RegisteredSkill | None:
        return self._skills.get(skill_id)

    def all(self) -> list[RegisteredSkill]:
        return [self._skills[k] for k in sorted(self._skills)]
