import hashlib
import json
from typing import Self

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
    max_cost_usd: float | None = Field(default=None, ge=0)
    schedulable: bool = False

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
        canonical = {
            "id": self.id,
            "version": self.version,
            "risk_tier": self.risk_tier.value,
            "approval_required": self.approval_required,
            "timeout_seconds": self.timeout_seconds,
            "max_cost_usd": self.max_cost_usd,
            "schedulable": self.schedulable,
            "input_schema": self.input_model.model_json_schema(),
            "output_schema": self.output_model.model_json_schema(),
        }
        blob = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode()).hexdigest()
