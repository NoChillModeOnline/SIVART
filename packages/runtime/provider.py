from collections.abc import AsyncGenerator
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict

# The four stages of a model-backed run, in order. Each may use its own model.
Stage = Literal["SCANNER", "PLANNER", "WORKER", "AUDITOR"]
STAGES: tuple[Stage, ...] = ("SCANNER", "PLANNER", "WORKER", "AUDITOR")
StageState = Literal["running", "completed", "failed", "not_run"]


class ProviderError(RuntimeError):
    """A provider call failed. Carries a reason code only; never upstream text or prompts."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class Usage(BaseModel):
    """What a provider reported. `measured` is False for anything the app only estimated."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    input_tokens: int | None = None
    output_tokens: int | None = None
    measured: bool
    billed_usd: float | None = None  # None = unknown; 0.0 only for local inference


class ProviderEvent(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["text", "usage"]
    text: str = ""
    usage: Usage | None = None


class ModelProvider(Protocol):
    name: str
    is_model: bool

    # An async generator, so a caller that stops reading early can close it (and the connection).
    def stream(self, system: str, user: str) -> AsyncGenerator[ProviderEvent]: ...
