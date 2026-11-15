from collections.abc import Iterable
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from packages.tools.calls import InvalidCallError, ToolCall, ValidatedCall, validate_call
from packages.tools.registry import RiskTier, ToolRegistry


class Decision(StrEnum):
    ALLOW = "allow"
    REQUIRE_APPROVAL = "require_approval"
    DENY = "deny"


class PolicyResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    decision: Decision
    reason: str
    call: ValidatedCall | None = None


class PolicyEngine:
    """Deterministic, default-deny authorization. No model output reaches this logic as policy.

    - unknown tool / invalid arguments / missing idempotency key -> deny
    - read (local) -> allow
    - external_read -> allow only if explicitly allowlisted, otherwise deny
    - write_internal -> allow only if explicitly allowlisted, otherwise deny
    - external_effect -> always require human approval (never allowlistable)
    """

    def __init__(
        self,
        registry: ToolRegistry,
        internal_write_allowlist: Iterable[str] = (),
        external_read_allowlist: Iterable[str] = (),
    ) -> None:
        self._registry = registry
        self._allowlist = self._checked(registry, internal_write_allowlist, RiskTier.WRITE_INTERNAL)
        self._external_reads = self._checked(
            registry, external_read_allowlist, RiskTier.EXTERNAL_READ
        )

    @staticmethod
    def _checked(registry: ToolRegistry, names: Iterable[str], tier: RiskTier) -> frozenset[str]:
        """An allowlist holds registered tools of exactly one tier; anything else is a wiring bug."""
        allowlist = frozenset(names)
        for name in sorted(allowlist):
            spec = registry.get(name)
            if spec is None:
                raise ValueError(f"allowlisted tool is not registered: {name}")
            if spec.risk_tier is not tier:
                raise ValueError(
                    f"only {tier} tools can be allowlisted here: {name} is {spec.risk_tier}"
                )
        return allowlist

    @property
    def registry(self) -> ToolRegistry:
        return self._registry

    def evaluate(self, call: ToolCall) -> PolicyResult:
        try:
            validated = validate_call(self._registry, call)
        except InvalidCallError as exc:
            return PolicyResult(decision=Decision.DENY, reason=exc.code)

        tier = validated.spec.risk_tier
        if tier is RiskTier.READ:
            return PolicyResult(decision=Decision.ALLOW, reason="read_allowed", call=validated)
        if tier is RiskTier.EXTERNAL_READ:
            if validated.spec.name in self._external_reads:
                return PolicyResult(
                    decision=Decision.ALLOW, reason="external_read_allowlisted", call=validated
                )
            return PolicyResult(decision=Decision.DENY, reason="external_read_not_allowlisted")
        if tier is RiskTier.WRITE_INTERNAL:
            if validated.spec.name in self._allowlist:
                return PolicyResult(
                    decision=Decision.ALLOW, reason="internal_write_allowlisted", call=validated
                )
            return PolicyResult(decision=Decision.DENY, reason="internal_write_not_allowlisted")
        if tier is RiskTier.EXTERNAL_EFFECT:
            return PolicyResult(
                decision=Decision.REQUIRE_APPROVAL,
                reason="external_effect_requires_approval",
                call=validated,
            )
        return PolicyResult(decision=Decision.DENY, reason="unknown_risk_tier")
