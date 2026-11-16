from collections.abc import Iterable
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator


class RiskTier(StrEnum):
    READ = "read"  # local reads only
    # A read from outside (a provider API). Allowed only for tools on the engine's explicit list. It
    # needs an idempotency key like any non-local tool, because its handler stores what it fetched.
    EXTERNAL_READ = "external_read"
    WRITE_INTERNAL = "write_internal"
    EXTERNAL_EFFECT = "external_effect"


class DuplicateToolError(ValueError):
    """A tool name was registered twice."""


class ToolSpec(BaseModel):
    """Declarative description of a tool. Execution lives elsewhere; this only describes it."""

    model_config = ConfigDict(frozen=True)

    name: str = Field(pattern=r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$")
    description: str
    risk_tier: RiskTier
    args_model: type[BaseModel]

    @field_validator("args_model")
    @classmethod
    def _arguments_must_forbid_extras(cls, model: type[BaseModel]) -> type[BaseModel]:
        if model.model_config.get("extra") != "forbid":
            raise ValueError(f"{model.__name__} must set model_config extra='forbid'")
        return model

    @property
    def requires_idempotency_key(self) -> bool:
        return self.risk_tier is not RiskTier.READ


class ToolRegistry:
    def __init__(self, specs: Iterable[ToolSpec] = ()) -> None:
        self._specs: dict[str, ToolSpec] = {}
        for spec in specs:
            self.register(spec)

    def register(self, spec: ToolSpec) -> None:
        if spec.name in self._specs:
            raise DuplicateToolError(f"tool already registered: {spec.name}")
        self._specs[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._specs.get(name)

    def names(self) -> list[str]:
        return sorted(self._specs)
