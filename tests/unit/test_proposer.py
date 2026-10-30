"""AnthropicProposer turns free text into an untrusted ToolCall proposal. It decides nothing."""

from datetime import date
from typing import Any

import anthropic
import httpx2  # the SDK's own HTTP layer: APIError wants its Request type
import pytest
from anthropic.types import Message, TextBlock, ToolUseBlock, Usage

from packages.models.proposer import (
    MAX_REQUEST_LENGTH,
    AnthropicProposer,
    ProposerError,
    derive_key,
)
from packages.tools.registry import ToolRegistry

MODEL = "claude-test-model"


def _message(*blocks: TextBlock | ToolUseBlock) -> Message:
    return Message(
        id="msg_1",
        content=list(blocks),
        model=MODEL,
        role="assistant",
        stop_reason="tool_use",
        type="message",
        usage=Usage(input_tokens=1, output_tokens=1),
    )


def _tool_use(name: str, tool_input: dict[str, Any], block_id: str = "tu_1") -> ToolUseBlock:
    return ToolUseBlock(id=block_id, name=name, input=tool_input, type="tool_use")


class FakeMessages:
    def __init__(self, reply: Message | Exception) -> None:
        self.reply = reply
        self.requests: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Message:
        self.requests.append(kwargs)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def _proposer(registry: ToolRegistry, reply: Message | Exception) -> tuple[Any, FakeMessages]:
    messages = FakeMessages(reply)
    return AnthropicProposer(messages=messages, registry=registry, model=MODEL), messages


async def test_offers_every_registered_tool_under_a_wire_safe_name(registry: ToolRegistry) -> None:
    proposer, messages = _proposer(registry, _message(TextBlock(text="nothing to do", type="text")))

    await proposer.propose("remember the milk")

    sent = messages.requests[0]
    assert sent["model"] == MODEL
    assert sent["messages"] == [{"role": "user", "content": "remember the milk"}]
    names = sorted(tool["name"] for tool in sent["tools"])
    assert names == ["email_send", "notes_create", "search_notes"]  # no dots on the wire


async def test_the_model_is_never_offered_an_idempotency_key(registry: ToolRegistry) -> None:
    proposer, messages = _proposer(registry, _message(TextBlock(text="no", type="text")))

    await proposer.propose("anything")

    for tool in messages.requests[0]["tools"]:
        assert "idempotency_key" not in tool["input_schema"].get("properties", {})


async def test_returns_a_dotted_tool_call_with_a_code_derived_key(registry: ToolRegistry) -> None:
    reply = _message(_tool_use("notes_create", {"title": "milk"}))
    proposer, _ = _proposer(registry, reply)

    proposal = await proposer.propose("remember the milk")

    assert proposal.reason is None
    assert proposal.call is not None
    assert proposal.call.tool == "notes.create"
    assert proposal.call.arguments == {"title": "milk"}
    assert proposal.call.idempotency_key is not None
    assert proposal.call.idempotency_key.startswith("propose:")


async def test_the_same_request_and_proposal_yield_the_same_key(registry: ToolRegistry) -> None:
    reply = _message(_tool_use("notes_create", {"title": "milk"}))
    proposer, _ = _proposer(registry, reply)

    first = await proposer.propose("remember the milk")
    second = await proposer.propose("remember the milk")
    other = await proposer.propose("remember the eggs")

    assert first.call is not None
    assert second.call is not None
    assert other.call is not None
    assert first.call.idempotency_key == second.call.idempotency_key
    assert other.call.idempotency_key != first.call.idempotency_key


def test_the_same_request_on_another_day_is_a_new_action() -> None:
    today, tomorrow = date(2026, 1, 1), date(2026, 1, 2)
    args = {"title": "milk"}

    same_day = derive_key("remember the milk", "notes.create", args, today)
    next_day = derive_key("remember the milk", "notes.create", args, tomorrow)

    assert same_day == derive_key("remember the milk", "notes.create", args, today)
    assert next_day != same_day


async def test_a_text_only_reply_is_no_proposal(registry: ToolRegistry) -> None:
    proposer, _ = _proposer(registry, _message(TextBlock(text="hello", type="text")))

    proposal = await proposer.propose("hi")

    assert proposal.call is None
    assert proposal.reason == "no_tool_call"


async def test_an_unregistered_tool_name_is_rejected(registry: ToolRegistry) -> None:
    proposer, _ = _proposer(registry, _message(_tool_use("shell_exec", {"cmd": "ls"})))

    proposal = await proposer.propose("list files")

    assert proposal.call is None
    assert proposal.reason == "unknown_tool"


async def test_more_than_one_tool_call_is_rejected(registry: ToolRegistry) -> None:
    reply = _message(
        _tool_use("notes_create", {"title": "a"}, "tu_1"),
        _tool_use("notes_create", {"title": "b"}, "tu_2"),
    )
    proposer, _ = _proposer(registry, reply)

    proposal = await proposer.propose("two notes")

    assert proposal.call is None
    assert proposal.reason == "multiple_tool_calls"


async def test_an_oversized_request_never_reaches_the_model(registry: ToolRegistry) -> None:
    proposer, messages = _proposer(registry, _message(TextBlock(text="no", type="text")))

    with pytest.raises(ProposerError) as raised:
        await proposer.propose("x" * (MAX_REQUEST_LENGTH + 1))

    assert raised.value.code == "request_too_long"
    assert messages.requests == []


async def test_an_sdk_failure_surfaces_a_code_and_hides_the_message(
    registry: ToolRegistry,
) -> None:
    secret_detail = "sk-ant-should-never-appear"  # pragma: allowlist secret
    failure = anthropic.APIConnectionError(
        message=secret_detail, request=httpx2.Request("POST", "https://example.test")
    )
    proposer, _ = _proposer(registry, failure)

    with pytest.raises(ProposerError) as raised:
        await proposer.propose("remember the milk")

    assert raised.value.code == "upstream_error"
    assert secret_detail not in str(raised.value)
