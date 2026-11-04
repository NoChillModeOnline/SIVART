"""Owner-facing approval endpoints, running on the in-memory stores."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr

from apps.api.approvals import build_approvals_router
from packages.policy.approvals import ApprovalStatus
from packages.policy.engine import PolicyEngine
from packages.policy.gate import ActionGate
from packages.policy.memory import InMemoryApprovalStore, InMemoryAuditLog
from packages.tools.calls import ToolCall
from packages.tools.registry import ToolRegistry

OWNER = "travis"
TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
AUTH = {"Authorization": f"Bearer {TOKEN}"}
START = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> None:
        self.now += delta


@dataclass(frozen=True)
class Harness:
    client: httpx.AsyncClient
    gate: ActionGate
    store: InMemoryApprovalStore
    audit: InMemoryAuditLog
    clock: Clock


def build_client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.fixture
async def api(registry: ToolRegistry) -> AsyncIterator[Harness]:
    clock, store, audit = Clock(), InMemoryApprovalStore(), InMemoryAuditLog()
    gate = ActionGate(
        engine=PolicyEngine(registry), approvals=store, audit=audit, owner_id=OWNER, clock=clock
    )
    app = FastAPI()
    app.include_router(
        build_approvals_router(
            gate=gate, store=store, owner_id=OWNER, owner_token=SecretStr(TOKEN), clock=clock
        )
    )
    async with build_client(app) as client:
        yield Harness(client=client, gate=gate, store=store, audit=audit, clock=clock)


async def submit(api: Harness, **arguments: str) -> str:
    call = ToolCall(
        tool="email.send",
        arguments={"to": "a@b.c", "subject": "hi", **arguments},
        idempotency_key=uuid4().hex,
    )
    outcome = await api.gate.submit(call, requested_by="agent")
    assert outcome.request is not None
    return str(outcome.request.id)


async def test_requests_without_a_token_are_rejected(api: Harness) -> None:
    response = await api.client.get("/approvals")

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize(
    "header",
    [
        "Bearer wrong-token-0123456789abcdef0123456789",
        f"Basic {TOKEN}",
        f"Bearer {TOKEN}x",
        "Bearer ",
    ],
)
async def test_wrong_credentials_are_rejected(api: Harness, header: str) -> None:
    response = await api.client.get("/approvals", headers={"Authorization": header})

    assert response.status_code == 401


async def test_authentication_is_checked_before_anything_else(api: Harness) -> None:
    response = await api.client.post(f"/approvals/{uuid4()}/approve")

    assert response.status_code == 401


async def test_api_is_disabled_when_no_owner_token_is_configured(registry: ToolRegistry) -> None:
    store = InMemoryApprovalStore()
    gate = ActionGate(
        engine=PolicyEngine(registry), approvals=store, audit=InMemoryAuditLog(), owner_id=OWNER
    )
    app = FastAPI()
    app.include_router(
        build_approvals_router(gate=gate, store=store, owner_id=OWNER, owner_token=None)
    )

    async with build_client(app) as client:
        response = await client.get("/approvals", headers=AUTH)

    assert response.status_code == 503


async def test_list_shows_pending_requests(api: Harness) -> None:
    request_id = await submit(api)

    response = await api.client.get("/approvals", headers=AUTH, params={"status": "pending"})

    assert response.status_code == 200
    (item,) = response.json()
    assert item["id"] == request_id
    assert item["tool"] == "email.send"
    assert item["status"] == "pending"
    assert item["arguments_redacted"]["subject"] == "hi"


async def test_responses_never_contain_redacted_values(api: Harness) -> None:
    await submit(api, token="hunter2")

    response = await api.client.get("/approvals", headers=AUTH)

    assert "hunter2" not in response.text
    assert response.json()[0]["hidden_fields"] == ["token"]


async def test_list_filters_by_status_and_returns_everything_without_a_filter(
    api: Harness,
) -> None:
    approved_id = await submit(api, subject="one")
    pending_id = await submit(api, subject="two")
    await api.client.post(f"/approvals/{approved_id}/approve", headers=AUTH)

    pending = await api.client.get("/approvals", headers=AUTH, params={"status": "pending"})
    everything = await api.client.get("/approvals", headers=AUTH)

    assert [item["id"] for item in pending.json()] == [pending_id]
    assert {item["id"] for item in everything.json()} == {approved_id, pending_id}


async def test_stale_requests_are_reported_as_expired_not_pending(api: Harness) -> None:
    request_id = await submit(api)
    api.clock.advance(timedelta(minutes=16))

    pending = await api.client.get("/approvals", headers=AUTH, params={"status": "pending"})
    expired = await api.client.get("/approvals", headers=AUTH, params={"status": "expired"})
    single = await api.client.get(f"/approvals/{request_id}", headers=AUTH)

    assert pending.json() == []
    assert [item["id"] for item in expired.json()] == [request_id]
    assert single.json()["status"] == "expired"


@pytest.mark.parametrize("params", [{"limit": "0"}, {"limit": "101"}, {"status": "bogus"}])
async def test_invalid_query_parameters_are_rejected(api: Harness, params: dict[str, str]) -> None:
    response = await api.client.get("/approvals", headers=AUTH, params=params)

    assert response.status_code == 422


async def test_encrypted_arguments_are_never_returned(api: Harness) -> None:
    request_id = await submit(api)

    listed = await api.client.get("/approvals", headers=AUTH)
    single = await api.client.get(f"/approvals/{request_id}", headers=AUTH)
    decided = await api.client.post(f"/approvals/{request_id}/approve", headers=AUTH)

    for response in (listed, single, decided):
        assert response.status_code == 200
        assert "sealed_arguments" not in response.text


async def test_get_returns_one_request(api: Harness) -> None:
    request_id = await submit(api)

    response = await api.client.get(f"/approvals/{request_id}", headers=AUTH)

    assert response.status_code == 200
    assert response.json()["id"] == request_id


async def test_get_unknown_request_is_404(api: Harness) -> None:
    response = await api.client.get(f"/approvals/{uuid4()}", headers=AUTH)

    assert response.status_code == 404


async def test_malformed_request_id_is_rejected(api: Harness) -> None:
    response = await api.client.get("/approvals/not-a-uuid", headers=AUTH)

    assert response.status_code == 422


async def test_approve_records_the_owner_decision(api: Harness) -> None:
    request_id = await submit(api)

    response = await api.client.post(f"/approvals/{request_id}/approve", headers=AUTH)

    assert response.status_code == 200
    assert response.json()["status"] == "approved"
    assert response.json()["decided_by"] == OWNER
    (stored,) = api.store.requests.values()
    assert stored.status is ApprovalStatus.APPROVED
    assert "approval_granted" in [event.event_type for event in api.audit.events]


async def test_deny_records_the_owner_decision(api: Harness) -> None:
    request_id = await submit(api)

    response = await api.client.post(f"/approvals/{request_id}/deny", headers=AUTH)

    assert response.status_code == 200
    assert response.json()["status"] == "denied"
    assert "approval_denied" in [event.event_type for event in api.audit.events]


async def test_deciding_twice_is_a_conflict(api: Harness) -> None:
    request_id = await submit(api)
    await api.client.post(f"/approvals/{request_id}/approve", headers=AUTH)

    again = await api.client.post(f"/approvals/{request_id}/approve", headers=AUTH)

    assert again.status_code == 409
    assert again.json() == {"detail": "not_pending"}


async def test_an_approval_can_be_revoked_but_a_denial_cannot_be_reversed(api: Harness) -> None:
    request_id = await submit(api)
    await api.client.post(f"/approvals/{request_id}/approve", headers=AUTH)

    revoked = await api.client.post(f"/approvals/{request_id}/deny", headers=AUTH)
    reversed_ = await api.client.post(f"/approvals/{request_id}/approve", headers=AUTH)

    assert revoked.status_code == 200
    assert revoked.json()["status"] == "denied"
    assert (reversed_.status_code, reversed_.json()) == (409, {"detail": "not_pending"})


async def test_deciding_an_expired_request_is_a_conflict(api: Harness) -> None:
    request_id = await submit(api)
    api.clock.advance(timedelta(minutes=16))

    response = await api.client.post(f"/approvals/{request_id}/approve", headers=AUTH)

    assert response.status_code == 409
    assert response.json() == {"detail": "expired"}


async def test_deciding_an_unknown_request_is_404(api: Harness) -> None:
    response = await api.client.post(f"/approvals/{uuid4()}/approve", headers=AUTH)

    assert response.status_code == 404
    assert response.json() == {"detail": "unknown_request"}
