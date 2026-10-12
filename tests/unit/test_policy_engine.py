import pytest

from packages.policy.engine import Decision, PolicyEngine
from packages.tools.calls import ToolCall
from packages.tools.registry import ToolRegistry

READ = ToolCall(tool="search.notes", arguments={"query": "q"})
WRITE = ToolCall(tool="notes.create", arguments={"title": "t"}, idempotency_key="k1")
EXTERNAL = ToolCall(
    tool="email.send", arguments={"to": "a@b.c", "subject": "s"}, idempotency_key="k2"
)


def test_reads_are_allowed(registry: ToolRegistry) -> None:
    result = PolicyEngine(registry).evaluate(READ)

    assert result.decision is Decision.ALLOW
    assert result.reason == "read_allowed"


def test_unknown_tools_are_denied(registry: ToolRegistry) -> None:
    result = PolicyEngine(registry).evaluate(ToolCall(tool="shell.run", arguments={"cmd": "ls"}))

    assert (result.decision, result.reason) == (Decision.DENY, "unknown_tool")


def test_invalid_arguments_are_denied(registry: ToolRegistry) -> None:
    result = PolicyEngine(registry).evaluate(ToolCall(tool="search.notes", arguments={}))

    assert (result.decision, result.reason) == (Decision.DENY, "invalid_arguments")


def test_writes_without_idempotency_key_are_denied(registry: ToolRegistry) -> None:
    call = ToolCall(tool="notes.create", arguments={"title": "t"})

    result = PolicyEngine(registry, internal_write_allowlist=["notes.create"]).evaluate(call)

    assert (result.decision, result.reason) == (Decision.DENY, "missing_idempotency_key")


def test_internal_writes_are_denied_by_default(registry: ToolRegistry) -> None:
    result = PolicyEngine(registry).evaluate(WRITE)

    assert (result.decision, result.reason) == (Decision.DENY, "internal_write_not_allowlisted")


def test_allowlisted_internal_writes_are_allowed(registry: ToolRegistry) -> None:
    result = PolicyEngine(registry, internal_write_allowlist=["notes.create"]).evaluate(WRITE)

    assert (result.decision, result.reason) == (Decision.ALLOW, "internal_write_allowlisted")


def test_external_effects_always_require_approval(registry: ToolRegistry) -> None:
    result = PolicyEngine(registry, internal_write_allowlist=["notes.create"]).evaluate(EXTERNAL)

    assert (result.decision, result.reason) == (
        Decision.REQUIRE_APPROVAL,
        "external_effect_requires_approval",
    )


def test_external_tools_cannot_be_allowlisted(registry: ToolRegistry) -> None:
    with pytest.raises(ValueError, match=r"email\.send"):
        PolicyEngine(registry, internal_write_allowlist=["email.send"])


def test_allowlist_must_name_registered_internal_write_tools(registry: ToolRegistry) -> None:
    with pytest.raises(ValueError, match=r"ghost\.tool"):
        PolicyEngine(registry, internal_write_allowlist=["ghost.tool"])
    with pytest.raises(ValueError, match=r"search\.notes"):
        PolicyEngine(registry, internal_write_allowlist=["search.notes"])


def test_evaluation_is_deterministic(registry: ToolRegistry) -> None:
    engine = PolicyEngine(registry, internal_write_allowlist=["notes.create"])

    assert engine.evaluate(EXTERNAL) == engine.evaluate(EXTERNAL)
    assert engine.evaluate(WRITE) == engine.evaluate(WRITE)


def test_allowed_results_carry_the_validated_call(registry: ToolRegistry) -> None:
    result = PolicyEngine(registry).evaluate(READ)

    assert result.call is not None
    assert result.call.spec.name == "search.notes"


def test_denials_carry_no_call(registry: ToolRegistry) -> None:
    result = PolicyEngine(registry).evaluate(ToolCall(tool="nope", arguments={}))

    assert result.call is None
