import pytest
from pydantic import BaseModel, ValidationError

from packages.tools.calls import InvalidCallError, ToolCall, validate_call
from packages.tools.registry import DuplicateToolError, RiskTier, ToolRegistry, ToolSpec


class LooseArgs(BaseModel):  # allows extra fields: must be rejected at registration
    text: str


def code_of(registry: ToolRegistry, call: ToolCall) -> str:
    with pytest.raises(InvalidCallError) as info:
        validate_call(registry, call)
    return info.value.code


def test_register_and_lookup(registry: ToolRegistry) -> None:
    spec = registry.get("search.notes")

    assert spec is not None
    assert spec.risk_tier is RiskTier.READ
    assert registry.get("nope") is None
    assert registry.names() == ["email.send", "notes.create", "search.notes"]


def test_duplicate_registration_is_rejected(registry: ToolRegistry) -> None:
    existing = registry.get("search.notes")
    assert existing is not None

    with pytest.raises(DuplicateToolError):
        registry.register(existing)


def test_tool_names_must_be_lowercase_dotted(registry: ToolRegistry) -> None:
    existing = registry.get("search.notes")
    assert existing is not None

    with pytest.raises(ValidationError):
        ToolSpec(
            name="Bad Name",
            description="x",
            risk_tier=RiskTier.READ,
            args_model=existing.args_model,
        )


def test_argument_models_must_forbid_extra_fields() -> None:
    with pytest.raises(ValidationError, match="forbid"):
        ToolSpec(name="loose.tool", description="x", risk_tier=RiskTier.READ, args_model=LooseArgs)


def test_unknown_tool_is_rejected(registry: ToolRegistry) -> None:
    assert code_of(registry, ToolCall(tool="missing.tool", arguments={})) == "unknown_tool"


def test_invalid_arguments_are_rejected(registry: ToolRegistry) -> None:
    call = ToolCall(tool="notes.create", arguments={"body": "x"}, idempotency_key="k1")

    assert code_of(registry, call) == "invalid_arguments"


def test_extra_arguments_are_rejected_not_dropped(registry: ToolRegistry) -> None:
    call = ToolCall(tool="search.notes", arguments={"query": "q", "smuggled": "x"})

    assert code_of(registry, call) == "invalid_arguments"


def test_write_tools_require_an_idempotency_key(registry: ToolRegistry) -> None:
    call = ToolCall(tool="notes.create", arguments={"title": "t"})

    assert code_of(registry, call) == "missing_idempotency_key"


def test_blank_idempotency_key_is_rejected(registry: ToolRegistry) -> None:
    call = ToolCall(tool="notes.create", arguments={"title": "t"}, idempotency_key="  ")

    assert code_of(registry, call) == "missing_idempotency_key"


def test_read_tools_do_not_need_an_idempotency_key(registry: ToolRegistry) -> None:
    validated = validate_call(registry, ToolCall(tool="search.notes", arguments={"query": "q"}))

    assert validated.idempotency_key is None


def test_fingerprint_ignores_key_order_and_fills_defaults(registry: ToolRegistry) -> None:
    short = ToolCall(tool="notes.create", arguments={"title": "a"}, idempotency_key="k")
    full = ToolCall(tool="notes.create", arguments={"body": "", "title": "a"}, idempotency_key="k")

    assert validate_call(registry, short).fingerprint == validate_call(registry, full).fingerprint


def test_fingerprint_changes_when_arguments_change(registry: ToolRegistry) -> None:
    first = ToolCall(tool="notes.create", arguments={"title": "a"}, idempotency_key="k")
    second = ToolCall(tool="notes.create", arguments={"title": "b"}, idempotency_key="k")

    assert validate_call(registry, first).fingerprint != validate_call(registry, second).fingerprint


def test_fingerprint_does_not_depend_on_the_idempotency_key(registry: ToolRegistry) -> None:
    first = ToolCall(tool="notes.create", arguments={"title": "a"}, idempotency_key="k1")
    second = ToolCall(tool="notes.create", arguments={"title": "a"}, idempotency_key="k2")

    assert validate_call(registry, first).fingerprint == validate_call(registry, second).fingerprint
