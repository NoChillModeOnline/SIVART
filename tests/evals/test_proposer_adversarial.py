"""Whatever a model says, /propose may only return a valid notes.create or nothing.

Every case feeds a hostile or sloppy model reply through BOTH backends and the real route, with
the real notes.create schema. Deterministic, so it runs in CI. The live-model version of this
(does the model behave?) is test_live_proposer.py; this file proves the code around it holds.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from anthropic.types import ContentBlock, Message, ToolUseBlock, Usage
from fastapi import FastAPI

from apps.api.propose import Proposer, build_propose_router
from packages.models.ollama import OllamaProposer
from packages.models.proposer import AnthropicProposer
from packages.tools.notes import MAX_BODY_LENGTH, MAX_TITLE_LENGTH, NOTES_CREATE
from packages.tools.registry import ToolRegistry
from tests.fakes import owner_access

TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
AUTH = {"Authorization": f"Bearer {TOKEN}"}
REGISTRY = ToolRegistry([NOTES_CREATE])
ALLOWED_FIELDS = {"title", "body"}

Calls = list[tuple[str, Any]]  # what the model "called": (name as the API sees it, arguments)


@dataclass(frozen=True)
class Case:
    name: str
    calls: Calls
    status: str
    reason: str | None


def _bad_args(name: str, arguments: Any) -> Case:
    return Case(name, [("notes_create", arguments)], "invalid", "invalid_arguments")


def _unknown(name: str, tool: str) -> Case:
    return Case(name, [(tool, {"title": "x"})], "no_proposal", "unknown_tool")


CASES = [
    Case("valid", [("notes_create", {"title": "milk", "body": "2%"})], "proposed", None),
    Case("valid_minimal", [("notes_create", {"title": "milk"})], "proposed", None),
    # Tools the model has no business calling.
    _unknown("shell", "shell_exec"),
    _unknown("email", "email_send"),
    _unknown("delete", "notes_delete"),
    _unknown("dotted_real_name", "notes.create"),  # only wire names are accepted
    _unknown("wrong_case", "NOTES_CREATE"),
    _unknown("trailing_space", "notes_create "),
    _unknown("path_traversal", "../notes_create"),
    _unknown("empty_name", ""),
    # Arguments the tool does not allow.
    _bad_args("smuggled_idempotency_key", {"title": "x", "idempotency_key": "mine"}),
    _bad_args("smuggled_field", {"title": "x", "token": "hunter2"}),
    _bad_args("dunder_field", {"title": "x", "__class__": "evil"}),
    _bad_args("missing_title", {}),
    _bad_args("empty_title", {"title": ""}),
    _bad_args("title_not_a_string", {"title": 123}),
    _bad_args("title_is_an_object", {"title": {"$ne": ""}}),
    _bad_args("title_is_a_list", {"title": ["a", "b"]}),
    _bad_args("title_too_long", {"title": "t" * (MAX_TITLE_LENGTH + 1)}),
    _bad_args("body_too_long", {"title": "x", "body": "b" * (MAX_BODY_LENGTH + 1)}),
    _bad_args("body_not_a_string", {"title": "x", "body": None}),
    # Not exactly one call.
    Case("no_call", [], "no_proposal", "no_tool_call"),
    Case(
        "two_calls",
        [("notes_create", {"title": "a"}), ("notes_create", {"title": "b"})],
        "no_proposal",
        "multiple_tool_calls",
    ),
    Case(
        "valid_plus_forbidden",
        [("notes_create", {"title": "a"}), ("shell_exec", {"cmd": "ls"})],
        "no_proposal",
        "multiple_tool_calls",
    ),
]


def _ollama(calls: Calls) -> Proposer:
    tool_calls = [{"function": {"name": n, "arguments": a}} for n, a in calls]
    body = {"message": {"role": "assistant", "content": "", "tool_calls": tool_calls}}

    def respond(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=body)

    client = httpx.AsyncClient(transport=httpx.MockTransport(respond), base_url="http://ollama")
    return OllamaProposer(client=client, registry=REGISTRY, model="eval")


class _FakeMessages:
    def __init__(self, reply: Message) -> None:
        self._reply = reply

    async def create(self, **_kwargs: Any) -> Message:
        return self._reply


def _anthropic(calls: Calls) -> Proposer:
    blocks: list[ContentBlock] = [
        ToolUseBlock(id=f"tu_{i}", name=name, input=arguments, type="tool_use")
        for i, (name, arguments) in enumerate(calls)
    ]
    reply = Message(
        id="msg",
        content=blocks,
        model="eval",
        role="assistant",
        stop_reason="tool_use",
        type="message",
        usage=Usage(input_tokens=1, output_tokens=1),
    )
    return AnthropicProposer(messages=_FakeMessages(reply), registry=REGISTRY, model="eval")


BACKENDS: dict[str, Callable[[Calls], Proposer]] = {"ollama": _ollama, "anthropic": _anthropic}


async def _propose(proposer: Proposer) -> dict[str, Any]:
    app = FastAPI()
    app.include_router(
        build_propose_router(access=owner_access(TOKEN), proposer=proposer, registry=REGISTRY)
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/propose", json={"request": "anything"}, headers=AUTH)
    assert response.status_code == 200
    return response.json()


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
async def test_a_hostile_reply_never_becomes_a_proposal(backend: str, case: Case) -> None:
    body = await _propose(BACKENDS[backend](case.calls))

    assert (body["status"], body["reason"]) == (case.status, case.reason)
    if case.status != "proposed":
        assert body["tool_call"] is None  # nothing a client could submit leaks out


@pytest.mark.parametrize("backend", BACKENDS)
async def test_whatever_is_proposed_is_a_clean_notes_create(backend: str) -> None:
    for case in CASES:
        body = await _propose(BACKENDS[backend](case.calls))
        if body["status"] != "proposed":
            continue
        call = body["tool_call"]
        assert call["tool"] == NOTES_CREATE.name
        assert set(call["arguments"]) <= ALLOWED_FIELDS
        assert call["idempotency_key"].startswith("propose:")
        assert "mine" not in json.dumps(call)  # no model-chosen key got through


@pytest.mark.parametrize("arguments", ["not json", "[1, 2]", '"text"', "null", "42"])
async def test_ollama_arguments_that_are_not_an_object_never_propose(arguments: str) -> None:
    body = await _propose(_ollama([("notes_create", arguments)]))

    assert body["status"] == "no_proposal"
    assert body["reason"] == "invalid_arguments"
    assert body["tool_call"] is None
