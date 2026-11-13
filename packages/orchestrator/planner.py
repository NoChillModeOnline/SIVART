"""Deterministic planner. Signal text may pick a known work-order type and fill a title; it can
never name a tool, a risk tier or an approval rule. Those come from this code."""

from datetime import datetime
from uuid import UUID, uuid4

from packages.models.proposer import derive_key
from packages.orchestrator.models import (
    MAX_TITLE_LENGTH,
    Blocked,
    Plan,
    Signal,
    Step,
    WorkOrderType,
)
from packages.tools.fake_tasks import FAKE_TASKS_CREATE

CREATE_TASK_PREFIX = "add task:"
CREATE_TASK_VERIFIER = "create_task"


def plan_signal(signal: Signal, work_order_id: UUID, now: datetime) -> Plan | Blocked:
    text = signal.text
    if not text.lower().startswith(CREATE_TASK_PREFIX):
        return Blocked(reason="unsupported_request")
    title = text[len(CREATE_TASK_PREFIX) :].strip()
    if not title:
        return Blocked(reason="empty_title")
    if len(title) > MAX_TITLE_LENGTH:
        return Blocked(reason="title_too_long")
    arguments = {"title": title}
    step = Step(
        id=uuid4(),
        work_order_id=work_order_id,
        seq=1,
        tool=FAKE_TASKS_CREATE.name,
        arguments=arguments,
        # Derived here, once, and stored: never supplied by the caller or the model.
        idempotency_key=derive_key(
            str(work_order_id), FAKE_TASKS_CREATE.name, arguments, now.date()
        ),
        verifier=CREATE_TASK_VERIFIER,
        created_at=now,
    )
    return Plan(type=WorkOrderType.CREATE_TASK, params={"title": title}, steps=(step,))
