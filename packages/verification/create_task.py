"""Verifier for create_task: reads the task back and compares it with what the work order asked for.

It sees only a `TaskReader`, so it cannot call `create` and cannot use the executor's output.
"""

from collections.abc import Callable, Mapping
from datetime import datetime
from uuid import UUID

from packages.core.clock import utc_now
from packages.tools.fake_tasks import TaskReader
from packages.verification.models import VerificationResult, VerificationStatus

NAME = "create_task"


class CreateTaskVerifier:
    def __init__(self, reader: TaskReader, clock: Callable[[], datetime] = utc_now) -> None:
        self._reader = reader
        self._clock = clock

    async def verify(
        self, *, work_order_id: UUID, idempotency_key: str, expected: Mapping[str, str]
    ) -> VerificationResult:
        def result(status: VerificationStatus, reason: str, **evidence: bool) -> VerificationResult:
            return VerificationResult(
                work_order_id=work_order_id,
                verifier=NAME,
                status=status,
                reason=reason,
                checked_at=self._clock(),
                evidence=dict(evidence),
            )

        try:
            task = await self._reader.read_back(idempotency_key)
        except Exception as exc:  # boundary: an unreadable effect is inconclusive, not a pass
            return result(VerificationStatus.INCONCLUSIVE, type(exc).__name__)
        if task is None:
            return result(VerificationStatus.FAILED, "task_missing", found=False)
        if task.title != expected.get("title"):
            return result(
                VerificationStatus.FAILED, "title_mismatch", found=True, title_matches=False
            )
        return result(VerificationStatus.PASSED, "verified", found=True, title_matches=True)
