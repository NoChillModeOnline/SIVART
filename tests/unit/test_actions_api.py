"""Owner endpoints that submit tool calls and execute approved ones, on in-memory stores."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from pydantic import BaseModel, SecretStr

from apps.api.actions import build_actions_router
from packages.policy.crypto import ArgumentCipher
from packages.policy.engine import PolicyEngine
from packages.policy.executor import Executor
from packages.policy.gate import ActionGate
from packages.policy.memory import InMemoryApprovalStore, InMemoryAuditLog
from packages.policy.seal import ActionSealer
from packages.tools.registry import ToolRegistry

OWNER = "travis"
TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
AUTH = {"Authorization": f"Bearer {TOKEN}"}

READ = {"tool": "search.notes", "arguments": {"query": "q"}}
NOTE = {"tool": "notes.create", "arguments": {"title": "t"}, "idempotency_key": "n1"}
EMAIL = {
    "tool": "email.send",
    "arguments": {"to": "a@b.c", "subject": "hi", "token": "hunter2"},
    "idempotency_key": "e1",
}


class Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[dict[str, Any], str | None]] = []
        self.error: Exception | None = None

    async def __call__(self, arguments: BaseModel, idempotency_key: str | None) -> dict[str, Any]:
        if self.error is not None:
            raise self.error
        self.calls.append((arguments.model_dump(), idempotency_key))
        return {"done": True}


@dataclass(frozen=True)
class Harness:
    client: httpx.AsyncClient
    gate: ActionGate
    handler: Recorder


@pytest.fixture
async def api(registry: ToolRegistry) -> AsyncIterator[Harness]:
    audit, sealer, handler = InMemoryAuditLog(), ActionSealer(), Recorder()
    gate = ActionGate(
        engine=PolicyEngine(registry, internal_write_allowlist=["notes.create"]),
        approvals=InMemoryApprovalStore(),
        audit=audit,
        owner_id=OWNER,
        cipher=ArgumentCipher(Fernet.generate_key().decode()),
        sealer=sealer,
    )
    executor = Executor(
        handlers=dict.fromkeys(["search.notes", "notes.create", "email.send"], handler),
        sealer=sealer,
        audit=audit,
    )
    app = FastAPI()
    app.include_router(
        build_actions_router(
            gate=gate, executor=executor, owner_id=OWNER, owner_token=SecretStr(TOKEN)
        )
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield Harness(client=client, gate=gate, handler=handler)


async def approved_email(api: Harness) -> str:
    response = await api.client.post("/actions", headers=AUTH, json=EMAIL)
    request_id = UUID(response.json()["request_id"])
    await api.gate.decide(request_id, approver=OWNER, approve=True)
    return str(request_id)


@pytest.mark.parametrize("path", ["/actions", f"/approvals/{uuid4()}/execute"])
async def test_endpoints_require_the_owner_token(api: Harness, path: str) -> None:
    response = await api.client.post(path, json=READ)

    assert response.status_code == 401
    assert api.handler.calls == []


async def test_read_calls_run_immediately(api: Harness) -> None:
    response = await api.client.post("/actions", headers=AUTH, json=READ)

    assert response.status_code == 200
    assert response.json()["status"] == "executed"
    assert response.json()["output"] == {"done": True}
    assert api.handler.calls == [({"query": "q"}, None)]


async def test_allowlisted_internal_writes_run_with_their_idempotency_key(api: Harness) -> None:
    response = await api.client.post("/actions", headers=AUTH, json=NOTE)

    assert response.status_code == 200
    assert response.json()["status"] == "executed"
    assert api.handler.calls == [({"title": "t", "body": ""}, "n1")]


async def test_external_effects_are_parked_and_nothing_runs(api: Harness) -> None:
    response = await api.client.post("/actions", headers=AUTH, json=EMAIL)

    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "pending_approval"
    assert body["request_id"]
    assert api.handler.calls == []


@pytest.mark.parametrize(
    ("payload", "reason"),
    [
        ({"tool": "shell.run", "arguments": {"cmd": "ls"}}, "unknown_tool"),
        ({"tool": "search.notes", "arguments": {}}, "invalid_arguments"),
        ({"tool": "notes.create", "arguments": {"title": "t"}}, "missing_idempotency_key"),
    ],
)
async def test_denied_calls_are_refused_with_the_policy_reason(
    api: Harness, payload: dict[str, Any], reason: str
) -> None:
    response = await api.client.post("/actions", headers=AUTH, json=payload)

    assert response.status_code == 403
    assert response.json()["status"] == "denied"
    assert response.json()["reason"] == reason
    assert api.handler.calls == []


@pytest.mark.parametrize("payload", [{}, {"arguments": {}}, {"tool": 7}, [1, 2]])
async def test_malformed_bodies_are_rejected(api: Harness, payload: Any) -> None:
    response = await api.client.post("/actions", headers=AUTH, json=payload)

    assert response.status_code == 422


async def test_an_approved_action_runs_with_the_original_arguments(api: Harness) -> None:
    request_id = await approved_email(api)

    response = await api.client.post(f"/approvals/{request_id}/execute", headers=AUTH)

    assert response.status_code == 200
    assert response.json()["status"] == "executed"
    assert api.handler.calls == [({"to": "a@b.c", "subject": "hi", "token": "hunter2"}, "e1")]
    assert "hunter2" not in response.text


async def test_nothing_runs_before_approval(api: Harness) -> None:
    pending = await api.client.post("/actions", headers=AUTH, json=EMAIL)
    request_id = pending.json()["request_id"]

    response = await api.client.post(f"/approvals/{request_id}/execute", headers=AUTH)

    assert response.status_code == 409
    assert response.json()["reason"] == "not_approved"
    assert api.handler.calls == []


async def test_an_approval_executes_only_once(api: Harness) -> None:
    request_id = await approved_email(api)
    await api.client.post(f"/approvals/{request_id}/execute", headers=AUTH)

    again = await api.client.post(f"/approvals/{request_id}/execute", headers=AUTH)

    assert again.status_code == 409
    assert len(api.handler.calls) == 1


async def test_a_failed_approved_run_is_spent_and_says_it_failed(api: Harness) -> None:
    request_id = await approved_email(api)
    api.handler.error = RuntimeError("down")

    failed = await api.client.post(f"/approvals/{request_id}/execute", headers=AUTH)
    again = await api.client.post(f"/approvals/{request_id}/execute", headers=AUTH)
    resubmitted = await api.client.post("/actions", headers=AUTH, json=EMAIL)

    assert (failed.status_code, failed.json()["reason"]) == (502, "RuntimeError")
    assert (again.status_code, again.json()["reason"]) == (409, "execution_failed")
    # The failed request stays spent; the same action can be asked for afresh, and needs approval.
    assert resubmitted.status_code == 202
    assert resubmitted.json()["status"] == "pending_approval"
    assert resubmitted.json()["request_id"] != str(request_id)
    assert api.handler.calls == []


async def test_executing_an_unknown_request_is_404(api: Harness) -> None:
    response = await api.client.post(f"/approvals/{uuid4()}/execute", headers=AUTH)

    assert response.status_code == 404
    assert response.json()["reason"] == "unknown_request"


async def test_handler_failures_are_reported_without_details(api: Harness) -> None:
    api.handler.error = RuntimeError("disk full at /secret/path password=hunter2")

    response = await api.client.post("/actions", headers=AUTH, json=NOTE)

    assert response.status_code == 502
    assert response.json()["status"] == "failed"
    assert response.json()["reason"] == "RuntimeError"
    assert "hunter2" not in response.text
    assert "/secret/path" not in response.text
