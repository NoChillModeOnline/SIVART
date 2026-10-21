"""POST /propose: owner-only, validates the model's proposal, and never submits or runs it."""

import inspect
from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr

from apps.api.propose import build_propose_router
from packages.models.proposer import MAX_REQUEST_LENGTH, Proposal, ProposerError
from packages.tools.calls import ToolCall
from packages.tools.registry import ToolRegistry

TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
AUTH = {"Authorization": f"Bearer {TOKEN}"}


class StubProposer:
    def __init__(self, outcome: Proposal | ProposerError) -> None:
        self.outcome = outcome
        self.requests: list[str] = []

    async def propose(self, request: str) -> Proposal:
        self.requests.append(request)
        if isinstance(self.outcome, ProposerError):
            raise self.outcome
        return self.outcome


def _client(
    registry: ToolRegistry, proposer: StubProposer, token: SecretStr | None
) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(
        build_propose_router(proposer=proposer, registry=registry, owner_token=token)
    )
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def _call(tool: str = "notes.create", **arguments: object) -> Proposal:
    arguments = arguments or {"title": "milk"}
    return Proposal(call=ToolCall(tool=tool, arguments=arguments, idempotency_key="propose:abc"))


@pytest.fixture
async def propose(registry: ToolRegistry) -> AsyncIterator[tuple[httpx.AsyncClient, StubProposer]]:
    stub = StubProposer(_call())
    async with _client(registry, stub, SecretStr(TOKEN)) as client:
        yield client, stub


async def test_requires_the_owner_token(propose: tuple[httpx.AsyncClient, StubProposer]) -> None:
    client, stub = propose

    response = await client.post("/propose", json={"request": "remember the milk"})

    assert response.status_code == 401
    assert stub.requests == []  # the model is never called for an unauthenticated caller


async def test_is_disabled_without_a_configured_token(registry: ToolRegistry) -> None:
    async with _client(registry, StubProposer(_call()), None) as client:
        response = await client.post("/propose", json={"request": "x"}, headers=AUTH)

    assert response.status_code == 503


async def test_returns_a_submit_ready_call_without_running_it(
    propose: tuple[httpx.AsyncClient, StubProposer],
) -> None:
    client, stub = propose

    response = await client.post("/propose", json={"request": "remember the milk"}, headers=AUTH)

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "proposed"
    assert body["tool_call"]["tool"] == "notes.create"
    assert body["tool_call"]["arguments"] == {"title": "milk", "body": ""}  # defaults filled in
    assert body["tool_call"]["idempotency_key"] == "propose:abc"
    assert stub.requests == ["remember the milk"]


async def test_the_router_has_no_way_to_submit_or_execute() -> None:
    parameters = set(inspect.signature(build_propose_router).parameters)

    # Proposer, registry, auth and rate limits only: no gate, no executor, no handlers.
    assert parameters == {"proposer", "registry", "owner_token", "failures", "requests"}


async def test_rejects_arguments_the_tool_does_not_allow(registry: ToolRegistry) -> None:
    stub = StubProposer(_call(title="milk", token="smuggled"))
    async with _client(registry, stub, SecretStr(TOKEN)) as client:
        response = await client.post("/propose", json={"request": "x"}, headers=AUTH)

    assert response.status_code == 200
    assert response.json() == {
        "status": "invalid",
        "tool_call": None,
        "reason": "invalid_arguments",
    }


async def test_rejects_a_tool_that_is_not_registered(registry: ToolRegistry) -> None:
    stub = StubProposer(_call("shell.exec", cmd="ls"))
    async with _client(registry, stub, SecretStr(TOKEN)) as client:
        response = await client.post("/propose", json={"request": "x"}, headers=AUTH)

    assert response.json() == {"status": "invalid", "tool_call": None, "reason": "unknown_tool"}


async def test_reports_when_the_model_proposed_nothing(registry: ToolRegistry) -> None:
    stub = StubProposer(Proposal(reason="no_tool_call"))
    async with _client(registry, stub, SecretStr(TOKEN)) as client:
        response = await client.post("/propose", json={"request": "hello"}, headers=AUTH)

    assert response.status_code == 200
    assert response.json() == {"status": "no_proposal", "tool_call": None, "reason": "no_tool_call"}


async def test_an_upstream_failure_is_a_502_with_a_code_only(registry: ToolRegistry) -> None:
    stub = StubProposer(ProposerError("upstream_error"))
    async with _client(registry, stub, SecretStr(TOKEN)) as client:
        response = await client.post("/propose", json={"request": "x"}, headers=AUTH)

    assert response.status_code == 502
    assert response.json() == {
        "status": "unavailable",
        "tool_call": None,
        "reason": "upstream_error",
    }


@pytest.mark.parametrize(
    "body",
    [
        {"request": ""},
        {"request": "x" * (MAX_REQUEST_LENGTH + 1)},
        {"request": "ok", "idempotency_key": "model-chosen"},
        {},
    ],
)
async def test_rejects_malformed_requests(
    propose: tuple[httpx.AsyncClient, StubProposer], body: dict[str, str]
) -> None:
    client, stub = propose

    response = await client.post("/propose", json=body, headers=AUTH)

    assert response.status_code == 422
    assert stub.requests == []
