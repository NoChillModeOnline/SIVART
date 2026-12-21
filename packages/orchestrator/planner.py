"""Deterministic planner. Signal text may pick a known work-order type and fill a title; it can
never name a tool, a risk tier or an approval rule. Those come from this code."""

import hashlib
import re
import unicodedata
from datetime import datetime
from uuid import UUID, uuid4

from packages.models.proposer import derive_key
from packages.orchestrator.models import (
    MAX_NOTE_BODY_LENGTH,
    MAX_TITLE_LENGTH,
    NOTE_FOLDER,
    Blocked,
    Plan,
    Signal,
    Step,
    WorkOrderType,
)
from packages.tools.fake_tasks import FAKE_TASKS_CREATE
from packages.tools.obsidian import OBSIDIAN_WRITE

CREATE_TASK_PREFIX = "add task:"
CREATE_TASK_VERIFIER = "create_task"
CREATE_NOTE_PREFIX = "add note:"
CREATE_NOTE_VERIFIER = "create_note"
NOTE_SEPARATOR = " | "
_SLUG_MAX = 40


def _slug(title: str) -> str:
    """Lower-case ASCII letters, digits and hyphens only; never empty."""
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_title.lower()).strip("-")[:_SLUG_MAX].strip("-")
    return slug or "note"


def _plan_note(signal: Signal, work_order_id: UUID, now: datetime) -> Plan | Blocked:
    rest = signal.text[len(CREATE_NOTE_PREFIX) :].strip()
    if rest.startswith(NOTE_SEPARATOR.strip()):  # a body with no title: the space was stripped away
        title, body = "", rest[1:]
    else:
        title, _, body = rest.partition(NOTE_SEPARATOR)
    title, body = title.strip(), body.strip()
    if not title:
        return Blocked(reason="empty_title")
    if len(title) > MAX_TITLE_LENGTH:
        return Blocked(reason="title_too_long")
    if len(body) > MAX_NOTE_BODY_LENGTH:
        return Blocked(reason="body_too_long")
    # The folder, file name and mode are code's, never the text's. The id suffix keeps one order's
    # note from colliding with another's, so a write-time conflict means something else wrote it.
    path = f"{NOTE_FOLDER}/{now:%Y-%m-%d}-{_slug(title)}-{work_order_id.hex[:8]}.md"
    content = f"# {title}\n\n{body}\n" if body else f"# {title}\n"
    arguments = {"path": path, "content": content, "mode": "create"}
    step = Step(
        id=uuid4(),
        work_order_id=work_order_id,
        seq=1,
        tool=OBSIDIAN_WRITE.name,
        arguments=arguments,
        idempotency_key=derive_key(str(work_order_id), OBSIDIAN_WRITE.name, arguments, now.date()),
        verifier=CREATE_NOTE_VERIFIER,
        created_at=now,
    )
    params = {
        "title": title,
        "body": body,
        "path": path,
        "content_sha256": hashlib.sha256(content.encode()).hexdigest(),
    }
    return Plan(type=WorkOrderType.CREATE_NOTE, params=params, steps=(step,))


def plan_signal(
    signal: Signal, work_order_id: UUID, now: datetime, *, notes_enabled: bool = False
) -> Plan | Blocked:
    """`notes_enabled` is False when no vault is configured: a note signal is then refused here."""
    text = signal.text
    if text.lower().startswith(CREATE_NOTE_PREFIX):
        if not notes_enabled:
            return Blocked(reason="vault_not_configured")
        return _plan_note(signal, work_order_id, now)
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
