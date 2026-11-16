"""The external_read tier: a network read that is allowed only for tools on an explicit list."""

from pathlib import Path

import pytest
from pydantic import BaseModel, ConfigDict

from apps.api.toolset import gate_registry, proposer_registry
from packages.policy.engine import Decision, PolicyEngine
from packages.policy.gate import ActionGate, GateKind
from packages.policy.memory import InMemoryApprovalStore, InMemoryAuditLog
from packages.tools.calls import ToolCall
from packages.tools.registry import RiskTier, ToolRegistry, ToolSpec

SYNC = "calendar.sync"


class SyncArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: str


class ReadArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str


class NoteArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str


class SendArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to: str


def _spec(name: str, tier: RiskTier, args: type[BaseModel]) -> ToolSpec:
    return ToolSpec(name=name, description=name, risk_tier=tier, args_model=args)


@pytest.fixture
def tools() -> ToolRegistry:
    return ToolRegistry(
        [
            _spec(SYNC, RiskTier.EXTERNAL_READ, SyncArgs),
            _spec("search.local", RiskTier.READ, ReadArgs),
            _spec("notes.create", RiskTier.WRITE_INTERNAL, NoteArgs),
            _spec("email.send", RiskTier.EXTERNAL_EFFECT, SendArgs),
        ]
    )


SYNC_CALL = ToolCall(tool=SYNC, arguments={"account_id": "a1"}, idempotency_key="k1")


def test_the_tier_has_a_stable_name_and_needs_a_key() -> None:
    assert RiskTier.EXTERNAL_READ.value == "external_read"
    assert _spec(SYNC, RiskTier.EXTERNAL_READ, SyncArgs).requires_idempotency_key
    assert not _spec("search.local", RiskTier.READ, ReadArgs).requires_idempotency_key


def test_an_allowlisted_external_read_is_allowed(tools: ToolRegistry) -> None:
    result = PolicyEngine(tools, external_read_allowlist=[SYNC]).evaluate(SYNC_CALL)

    assert (result.decision, result.reason) == (Decision.ALLOW, "external_read_allowlisted")
    assert result.call is not None


def test_an_external_read_is_denied_unless_listed(tools: ToolRegistry) -> None:
    result = PolicyEngine(tools).evaluate(SYNC_CALL)

    assert (result.decision, result.reason) == (Decision.DENY, "external_read_not_allowlisted")
    assert result.call is None


def test_the_writes_allowlist_does_not_allow_an_external_read(tools: ToolRegistry) -> None:
    with pytest.raises(ValueError, match=r"calendar\.sync"):
        PolicyEngine(tools, internal_write_allowlist=[SYNC])


def test_an_external_read_without_a_key_is_denied(tools: ToolRegistry) -> None:
    call = ToolCall(tool=SYNC, arguments={"account_id": "a1"})

    result = PolicyEngine(tools, external_read_allowlist=[SYNC]).evaluate(call)

    assert (result.decision, result.reason) == (Decision.DENY, "missing_idempotency_key")


def test_an_external_read_with_bad_arguments_is_denied(tools: ToolRegistry) -> None:
    call = ToolCall(tool=SYNC, arguments={"account_id": "a1", "extra": 1}, idempotency_key="k1")

    result = PolicyEngine(tools, external_read_allowlist=[SYNC]).evaluate(call)

    assert (result.decision, result.reason) == (Decision.DENY, "invalid_arguments")


@pytest.mark.parametrize("name", ["email.send", "notes.create", "search.local"])
def test_only_external_read_tools_can_be_on_the_external_read_list(
    tools: ToolRegistry, name: str
) -> None:
    with pytest.raises(ValueError, match=name.replace(".", r"\.")):
        PolicyEngine(tools, external_read_allowlist=[name])


def test_the_external_read_list_must_name_registered_tools(tools: ToolRegistry) -> None:
    with pytest.raises(ValueError, match=r"ghost\.tool"):
        PolicyEngine(tools, external_read_allowlist=["ghost.tool"])


def test_external_effects_still_require_approval_with_an_external_read_list(
    tools: ToolRegistry,
) -> None:
    call = ToolCall(tool="email.send", arguments={"to": "a@b.c"}, idempotency_key="k2")

    result = PolicyEngine(tools, external_read_allowlist=[SYNC]).evaluate(call)

    assert (result.decision, result.reason) == (
        Decision.REQUIRE_APPROVAL,
        "external_effect_requires_approval",
    )


def test_the_other_tiers_behave_as_before(tools: ToolRegistry) -> None:
    engine = PolicyEngine(
        tools, internal_write_allowlist=["notes.create"], external_read_allowlist=[SYNC]
    )

    read = engine.evaluate(ToolCall(tool="search.local", arguments={"query": "q"}))
    note = engine.evaluate(
        ToolCall(tool="notes.create", arguments={"title": "t"}, idempotency_key="n1")
    )

    assert (read.decision, read.reason) == (Decision.ALLOW, "read_allowed")
    assert (note.decision, note.reason) == (Decision.ALLOW, "internal_write_allowlisted")


async def test_the_gate_authorizes_an_allowlisted_read_without_an_approval(
    tools: ToolRegistry,
) -> None:
    approvals, audit = InMemoryApprovalStore(), InMemoryAuditLog()
    gate = ActionGate(
        engine=PolicyEngine(tools, external_read_allowlist=[SYNC]),
        approvals=approvals,
        audit=audit,
        owner_id="travis",
    )

    outcome = await gate.submit(SYNC_CALL, requested_by="travis")

    assert outcome.kind is GateKind.AUTHORIZED
    assert outcome.action is not None
    assert approvals.requests == {}
    assert [e.event_type for e in audit.events] == ["call_evaluated"]
    assert audit.events[0].decision == "allow"


async def test_the_gate_denies_an_unlisted_read_and_still_audits_it(tools: ToolRegistry) -> None:
    approvals, audit = InMemoryApprovalStore(), InMemoryAuditLog()
    gate = ActionGate(
        engine=PolicyEngine(tools), approvals=approvals, audit=audit, owner_id="travis"
    )

    outcome = await gate.submit(SYNC_CALL, requested_by="travis")

    assert (outcome.kind, outcome.reason) == (GateKind.DENIED, "external_read_not_allowlisted")
    assert approvals.requests == {}
    assert [e.decision for e in audit.events] == ["deny"]


@pytest.mark.parametrize("vault", [None, Path("vault")], ids=["no-vault", "vault"])
def test_a_model_can_never_propose_an_external_read(vault: Path | None) -> None:
    proposable = proposer_registry(vault)

    tiers = {name: spec.risk_tier for name in proposable.names() if (spec := proposable.get(name))}

    assert tiers  # the registry is not empty, so this check means something
    assert RiskTier.EXTERNAL_READ not in tiers.values()
    assert set(proposable.names()) <= set(gate_registry(vault).names())
