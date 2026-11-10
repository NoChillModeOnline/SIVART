"""Approvals accept the browser/desktop session cookie, with the same guards as the runs routes."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr

from apps.api.approvals import build_approvals_router
from apps.api.ratelimit import SlidingWindowLimiter
from apps.api.session import CSRF_HEADER, SESSION_COOKIE, SessionSigner
from packages.policy.approvals import ApprovalStatus
from packages.policy.engine import PolicyEngine
from packages.policy.gate import ActionGate
from packages.policy.memory import InMemoryApprovalStore, InMemoryAuditLog
from packages.tools.calls import ToolCall
from packages.tools.registry import ToolRegistry

OWNER = "travis"
TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


@dataclass(frozen=True)
class Harness:
    client: httpx.AsyncClient
    gate: ActionGate
    store: InMemoryApprovalStore
    signer: SessionSigner
    requests: SlidingWindowLimiter

    def cookie(self) -> dict[str, str]:
        return {SESSION_COOKIE: self.signer.issue()[0]}


@pytest.fixture
async def api(registry: ToolRegistry) -> AsyncIterator[Harness]:
    store, audit = InMemoryApprovalStore(), InMemoryAuditLog()
    gate = ActionGate(
        engine=PolicyEngine(registry),
        approvals=store,
        audit=audit,
        owner_id=OWNER,
        clock=lambda: NOW,
    )
    signer = SessionSigner(SecretStr(TOKEN), ttl=timedelta(hours=1), clock=lambda: NOW)
    requests = SlidingWindowLimiter(limit=3, window_seconds=60)
    app = FastAPI()
    app.include_router(
        build_approvals_router(
            gate=gate,
            store=store,
            owner_id=OWNER,
            owner_token=SecretStr(TOKEN),
            clock=lambda: NOW,
            requests=requests,
            sessions=signer,
            allowed_hosts=("test",),
        )
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield Harness(client=client, gate=gate, store=store, signer=signer, requests=requests)


async def pending_id(api: Harness) -> str:
    call = ToolCall(
        tool="email.send",
        arguments={"to": "a@b.c", "subject": "hi"},
        idempotency_key=uuid4().hex,
    )
    outcome = await api.gate.submit(call, requested_by="agent")
    assert outcome.request is not None
    return str(outcome.request.id)


async def test_a_session_cookie_can_list_pending_approvals(api: Harness) -> None:
    await pending_id(api)

    response = await api.client.get("/approvals?status=pending", cookies=api.cookie())

    assert response.status_code == 200
    assert len(response.json()) == 1


async def test_a_session_cookie_can_approve_with_the_csrf_header(api: Harness) -> None:
    request_id = await pending_id(api)

    response = await api.client.post(
        f"/approvals/{request_id}/approve", cookies=api.cookie(), headers={CSRF_HEADER: "1"}
    )

    assert response.status_code == 200
    assert response.json()["status"] == ApprovalStatus.APPROVED.value


async def test_a_cookie_write_without_the_csrf_header_is_refused(api: Harness) -> None:
    request_id = await pending_id(api)

    response = await api.client.post(f"/approvals/{request_id}/approve", cookies=api.cookie())

    assert response.status_code == 403
    stored = await api.store.get(UUID(request_id))
    assert stored is not None
    assert stored.status is ApprovalStatus.PENDING


async def test_a_forged_session_cookie_is_refused(api: Harness) -> None:
    response = await api.client.get("/approvals", cookies={SESSION_COOKIE: "1.2.forged"})

    assert response.status_code == 401


async def test_a_cookie_from_a_host_that_is_not_allowed_is_refused(api: Harness) -> None:
    response = await api.client.get(
        "/approvals", cookies=api.cookie(), headers={"host": "evil.example"}
    )

    assert response.status_code == 403


async def test_a_signed_out_cookie_is_refused(api: Harness) -> None:
    cookies = api.cookie()
    api.signer.revoke_all()

    response = await api.client.get("/approvals", cookies=cookies)

    assert response.status_code == 401


async def test_cookie_requests_spend_the_request_budget(api: Harness) -> None:
    for _ in range(3):
        assert (await api.client.get("/approvals", cookies=api.cookie())).status_code == 200

    response = await api.client.get("/approvals", cookies=api.cookie())

    assert response.status_code == 429
