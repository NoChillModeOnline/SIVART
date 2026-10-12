import hashlib
import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from packages.tools.registry import ToolRegistry, ToolSpec

MAX_IDEMPOTENCY_KEY_LENGTH = 128


class InvalidCallError(ValueError):
    """A tool call failed validation. `code` is a stable machine-readable reason."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ToolCall(BaseModel):
    """A proposed tool invocation, e.g. derived from model output. Untrusted until validated."""

    model_config = ConfigDict(frozen=True)

    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = None


class ValidatedCall(BaseModel):
    """A call that matched a registered tool, its argument schema and its key requirements."""

    model_config = ConfigDict(frozen=True)

    spec: ToolSpec
    arguments: dict[str, Any]
    idempotency_key: str | None
    fingerprint: str


def compute_fingerprint(tool: str, arguments: dict[str, Any]) -> str:
    """SHA-256 over the tool name and canonical (sorted, compact) validated arguments."""
    canonical = json.dumps(
        {"tool": tool, "arguments": arguments},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def validate_call(registry: ToolRegistry, call: ToolCall) -> ValidatedCall:
    spec = registry.get(call.tool)
    if spec is None:
        raise InvalidCallError("unknown_tool")

    try:
        parsed = spec.args_model.model_validate(call.arguments)
    except ValidationError as exc:
        raise InvalidCallError("invalid_arguments") from exc
    arguments = parsed.model_dump(mode="json")

    key: str | None = None
    if spec.requires_idempotency_key:
        key = (call.idempotency_key or "").strip()
        if not key or len(key) > MAX_IDEMPOTENCY_KEY_LENGTH:
            raise InvalidCallError("missing_idempotency_key")

    return ValidatedCall(
        spec=spec,
        arguments=arguments,
        idempotency_key=key,
        fingerprint=compute_fingerprint(spec.name, arguments),
    )
