import hashlib
import json
import re
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from packages.tools.registry import RiskTier


class SkillManifest(BaseModel):
    """What a skill is allowed to be. Registered explicitly in code; Markdown is never trusted."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9-]*$")
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    description: str
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    risk_tier: RiskTier
    approval_required: bool
    timeout_seconds: int = Field(gt=0, le=3600)
    schedulable: bool = False
    # Skill ids this skill may start as sub-agents (child runs). Pinned in the hash like any power.
    spawns: tuple[str, ...] = ()
    # Tool names this skill may propose for the owner's approval (see ProposalSink). Pinned in the
    # hash like `spawns`. A proposal is parked for the owner; the skill never gets to run the tool.
    proposes: tuple[str, ...] = ()
    # False: the skill never calls a model, so the service skips provider selection (no probe).
    uses_model: bool = True

    @field_validator("spawns")
    @classmethod
    def _spawn_ids_must_look_like_skill_ids(cls, ids: tuple[str, ...]) -> tuple[str, ...]:
        for skill_id in ids:
            if re.fullmatch(r"[a-z][a-z0-9-]*", skill_id) is None:
                raise ValueError(f"not a skill id: {skill_id!r}")
        return ids

    @field_validator("proposes")
    @classmethod
    def _proposed_names_must_look_like_tool_names(cls, names: tuple[str, ...]) -> tuple[str, ...]:
        for name in names:
            if re.fullmatch(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*", name) is None:
                raise ValueError(f"not a tool name: {name!r}")
        return names

    @field_validator("input_model")
    @classmethod
    def _input_must_forbid_extras(cls, model: type[BaseModel]) -> type[BaseModel]:
        if model.model_config.get("extra") != "forbid":
            raise ValueError(f"{model.__name__} must set model_config extra='forbid'")
        return model

    @model_validator(mode="after")
    def _external_effects_need_approval(self) -> Self:
        if self.risk_tier is RiskTier.EXTERNAL_EFFECT and not self.approval_required:
            raise ValueError("external effects always require approval")
        return self

    @property
    def manifest_hash(self) -> str:
        """Changes whenever anything granting or limiting power changes, so approvals can pin it."""
        canonical: dict[str, Any] = {
            "id": self.id,
            "version": self.version,
            "risk_tier": self.risk_tier.value,
            "approval_required": self.approval_required,
            "timeout_seconds": self.timeout_seconds,
            "schedulable": self.schedulable,
            "input_schema": self.input_model.model_json_schema(),
            "output_schema": self.output_model.model_json_schema(),
        }
        if self.spawns:  # left out when empty so skills that spawn nothing keep their hash
            canonical["spawns"] = sorted(self.spawns)
        if self.proposes:  # likewise left out when empty
            canonical["proposes"] = sorted(self.proposes)
        if not self.uses_model:  # likewise left out at the default
            canonical["uses_model"] = False
        blob = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode()).hexdigest()
