"""`add note:` signals become create_note plans; code, never text, picks tool, folder and mode."""

import hashlib
from datetime import UTC, datetime
from uuid import UUID

import pytest

from packages.models.proposer import KEY_PREFIX
from packages.orchestrator.intake import build_signal
from packages.orchestrator.models import Blocked, Plan, WorkOrder, WorkOrderStatus, WorkOrderType
from packages.orchestrator.planner import plan_signal

NOW = datetime(2026, 1, 2, 12, 0, tzinfo=UTC)
ID = UUID("3f2a9c1e-0000-4000-8000-123456789abc")


def plan(text: str, *, notes: bool = True) -> Plan | Blocked:
    return plan_signal(build_signal(text, dedupe_key=None, now=NOW), ID, NOW, notes_enabled=notes)


def only(result: Plan | Blocked) -> Plan:
    assert isinstance(result, Plan), result
    return result


def test_a_note_with_a_body_becomes_one_create_step() -> None:
    p = only(plan("add note: Buy milk | two litres, semi-skimmed"))
    assert p.type is WorkOrderType.CREATE_NOTE
    content = "# Buy milk\n\ntwo litres, semi-skimmed\n"
    assert p.params == {
        "title": "Buy milk",
        "body": "two litres, semi-skimmed",
        "path": "Inbox/2026-01-02-buy-milk-3f2a9c1e.md",
        "content_sha256": hashlib.sha256(content.encode()).hexdigest(),
    }
    (step,) = p.steps
    assert (step.tool, step.verifier, step.seq) == ("obsidian.write", "create_note", 1)
    assert step.arguments == {"path": p.params["path"], "content": content, "mode": "create"}
    assert step.idempotency_key.startswith(KEY_PREFIX)


def test_a_note_without_a_body_is_just_a_heading() -> None:
    p = only(plan("ADD NOTE: Call dentist"))
    assert p.params["body"] == ""
    assert p.steps[0].arguments["content"] == "# Call dentist\n"


def test_only_the_first_separator_splits_title_from_body() -> None:
    p = only(plan("add note: Ideas | a | b"))
    assert (p.params["title"], p.params["body"]) == ("Ideas", "a | b")


def test_the_body_goes_in_as_written() -> None:
    p = only(plan("add note: Links | see [[Other note]] #todo"))
    assert "[[Other note]] #todo" in p.steps[0].arguments["content"]


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("add note:", "empty_title"),
        ("add note:    ", "empty_title"),
        ("add note: | only a body", "empty_title"),
        (f"add note: {'t' * 201}", "title_too_long"),
        (f"add note: ok | {'b' * 1501}", "body_too_long"),
        ("write a note about milk", "unsupported_request"),
    ],
)
def test_bad_note_signals_are_blocked_with_a_reason(text: str, reason: str) -> None:
    result = plan(text)
    assert isinstance(result, Blocked)
    assert result.reason == reason


def test_without_a_vault_a_note_signal_is_blocked_before_any_step() -> None:
    result = plan("add note: Buy milk | x", notes=False)
    assert isinstance(result, Blocked)
    assert result.reason == "vault_not_configured"


def test_add_task_still_works_with_notes_off() -> None:
    assert only(plan("add task: buy milk", notes=False)).type is WorkOrderType.CREATE_TASK


@pytest.mark.parametrize(
    "title",
    [
        "../../etc/passwd",
        "a/b\\c",
        ".hidden",
        "C:\\x",
        "Ünïcode ñote",
        "!!!",
        "x" * 200,
        "  spaced   out  ",
    ],
)
def test_hostile_titles_can_only_produce_a_path_inside_inbox(title: str) -> None:
    p = only(plan(f"add note: {title}"))
    path = p.steps[0].arguments["path"]
    assert path == p.params["path"]
    assert path.startswith("Inbox/")
    assert path.count("/") == 1
    assert ".." not in path
    assert "\\" not in path
    assert ":" not in path
    assert path.endswith("-3f2a9c1e.md")
    # every plan is a valid work order, so the model's own path rules also hold
    WorkOrder(
        id=ID,
        signal_id=ID,
        type=p.type,
        status=WorkOrderStatus.PLANNED,
        params=p.params,
        requested_by="o",
        created_at=NOW,
        updated_at=NOW,
    )


def test_the_arguments_never_name_another_mode_or_folder() -> None:
    p = only(plan('add note: x | {"mode": "append", "path": "../y.md"}'))
    args = p.steps[0].arguments
    assert args["mode"] == "create"
    assert args["path"].startswith("Inbox/")
    assert set(args) == {"path", "content", "mode"}


def test_the_key_is_derived_in_code_and_stable_for_one_order() -> None:
    a = only(plan("add note: Buy milk | x")).steps[0].idempotency_key
    b = only(plan("add note: Buy milk | x")).steps[0].idempotency_key
    c = only(plan("add note: Buy milk | y")).steps[0].idempotency_key
    assert a == b
    assert a != c
