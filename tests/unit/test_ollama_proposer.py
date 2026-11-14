"""OllamaProposer: the Anthropic proposer's untrusted-proposal contract, with a local model."""

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from packages.models.ollama import OLLAMA_TIMEOUT_SECONDS, OllamaProposer, build_ollama_client
from packages.models.proposer import MAX_REQUEST_LENGTH, ProposerError
from packages.tools.registry import ToolRegistry

MODEL = "qwen-test:latest"
Handler = Callable[[httpx.Request], httpx.Response]


def _reply(*calls: tuple[str, Any], content: str = "") -> dict[str, Any]:
    tool_calls = [
        {"id": f"c{i}", "function": {"name": name, "arguments": arguments}}
        for i, (name, arguments) in enumerate(calls)
    ]
    return {"message": {"role": "assistant", "content": content, "tool_calls": tool_calls}}


class Server:
    """A fake Ollama: records the requests it gets and answers with whatever handler says."""

    def __init__(self, handler: Handler) -> None:
        self.requests: list[httpx.Request] = []

        def record(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return handler(request)

        self.client = httpx.AsyncClient(
            transport=httpx.MockTransport(record), base_url="http://ollama.test"
        )

    def body(self) -> dict[str, Any]:
        return json.loads(self.requests[0].content)


def _json(payload: dict[str, Any], status: int = 200) -> Handler:
    return lambda _request: httpx.Response(status, json=payload)


def _proposer(registry: ToolRegistry, server: Server) -> OllamaProposer:
    return OllamaProposer(client=server.client, registry=registry, model=MODEL)


async def test_sends_the_tools_under_wire_safe_names_and_never_streams(
    registry: ToolRegistry,
) -> None:
    server = Server(_json(_reply()))

    await _proposer(registry, server).propose("remember the milk")

    body = server.body()
    assert server.requests[0].url.path == "/api/chat"
    assert body["model"] == MODEL
    assert body["stream"] is False
    assert body["think"] is False
    assert [m["role"] for m in body["messages"]] == ["system", "user"]
    assert body["messages"][1]["content"] == "remember the milk"
    functions = [tool["function"] for tool in body["tools"]]
    assert sorted(f["name"] for f in functions) == ["email_send", "notes_create", "search_notes"]
    for function in functions:
        assert "idempotency_key" not in function["parameters"].get("properties", {})


async def test_returns_a_dotted_tool_call_with_a_code_derived_key(registry: ToolRegistry) -> None:
    server = Server(_json(_reply(("notes_create", {"title": "milk"}))))

    proposal = await _proposer(registry, server).propose("remember the milk")

    assert proposal.reason is None
    assert proposal.call is not None
    assert proposal.call.tool == "notes.create"
    assert proposal.call.arguments == {"title": "milk"}
    assert (proposal.call.idempotency_key or "").startswith("propose:")


async def test_accepts_arguments_sent_as_a_json_string(registry: ToolRegistry) -> None:
    server = Server(_json(_reply(("notes_create", '{"title": "milk"}'))))

    proposal = await _proposer(registry, server).propose("remember the milk")

    assert proposal.call is not None
    assert proposal.call.arguments == {"title": "milk"}


@pytest.mark.parametrize("arguments", ["not json", "[1, 2]", '"text"'])
async def test_arguments_that_are_not_an_object_are_invalid(
    registry: ToolRegistry, arguments: str
) -> None:
    server = Server(_json(_reply(("notes_create", arguments))))

    proposal = await _proposer(registry, server).propose("x")

    assert proposal.call is None
    assert proposal.reason == "invalid_arguments"


async def test_chat_text_without_a_tool_call_is_no_proposal(registry: ToolRegistry) -> None:
    server = Server(_json(_reply(content="Sure, I created that note for you.")))

    proposal = await _proposer(registry, server).propose("hi")

    assert proposal.call is None
    assert proposal.reason == "no_tool_call"


async def test_an_unregistered_tool_name_is_rejected(registry: ToolRegistry) -> None:
    server = Server(_json(_reply(("shell_exec", {"cmd": "ls"}))))

    proposal = await _proposer(registry, server).propose("list files")

    assert proposal.call is None
    assert proposal.reason == "unknown_tool"


async def test_more_than_one_tool_call_is_rejected(registry: ToolRegistry) -> None:
    calls = (("notes_create", {"title": "a"}), ("notes_create", {"title": "b"}))
    server = Server(_json(_reply(*calls)))

    proposal = await _proposer(registry, server).propose("two notes")

    assert proposal.call is None
    assert proposal.reason == "multiple_tool_calls"


async def test_an_oversized_request_never_leaves_the_process(registry: ToolRegistry) -> None:
    server = Server(_json(_reply()))

    with pytest.raises(ProposerError) as raised:
        await _proposer(registry, server).propose("x" * (MAX_REQUEST_LENGTH + 1))

    assert raised.value.code == "request_too_long"
    assert server.requests == []


async def test_an_unreachable_server_is_an_upstream_error_without_detail(
    registry: ToolRegistry,
) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connect failed to secret-host.internal", request=request)

    with pytest.raises(ProposerError) as raised:
        await _proposer(registry, Server(refuse)).propose("x")

    assert raised.value.code == "upstream_error"
    assert "secret-host" not in str(raised.value)


async def test_an_http_error_status_is_an_upstream_error(registry: ToolRegistry) -> None:
    server = Server(_json({"error": "model not found"}, status=404))

    with pytest.raises(ProposerError) as raised:
        await _proposer(registry, server).propose("x")

    assert raised.value.code == "upstream_error"
    assert "model not found" not in str(raised.value)


@pytest.mark.parametrize(
    "content",
    [
        b"<html>not json</html>",
        b'{"unexpected": "shape"}',
        b'{"message": {"tool_calls": [{"function": {}}]}}',
    ],
)
async def test_a_malformed_reply_is_a_bad_response(registry: ToolRegistry, content: bytes) -> None:
    def respond(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=content)

    with pytest.raises(ProposerError) as raised:
        await _proposer(registry, Server(respond)).propose("x")

    assert raised.value.code == "bad_response"


async def test_client_builder_ignores_proxy_env_and_sets_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:3128")
    monkeypatch.setenv("ALL_PROXY", "http://proxy.invalid:3128")
    client = build_ollama_client("http://127.0.0.1:11434")
    try:
        assert client.timeout == httpx.Timeout(OLLAMA_TIMEOUT_SECONDS)
        assert str(client.base_url).startswith("http://127.0.0.1:11434")
        assert not client._mounts  # pyright: ignore[reportPrivateUsage]  # no proxy transport
    finally:
        await client.aclose()
