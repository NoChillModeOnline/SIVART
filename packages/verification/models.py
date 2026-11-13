"""What an independent verifier concluded after reading the effect back."""

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class VerificationStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    INCONCLUSIVE = "inconclusive"  # could not read the effect back; says nothing either way


class VerificationResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    work_order_id: UUID
    verifier: str
    status: VerificationStatus
    reason: str  # a stable code
    checked_at: datetime
    evidence: dict[str, str | int | float | bool | None]  # small primitives, never content
