"""The actions routes accept the session cookie with the same guards as the approvals routes."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr

from apps.api.actions import build_actions_router
from apps.api.ratelimit import SlidingWindowLimiter
from apps.api.session import CSRF_HEADER, SESSION_COOKIE, SessionSigner
from packages.policy.engine import PolicyEngine
from packages.policy.executor import Executor
from packages.policy.gate import ActionGate
from packages.policy.memory import InMemoryApprovalStore, InMemoryAuditLog
from packages.policy.seal import ActionSealer
from packages.tools.registry import ToolRegistry

OWNER = "travis"
TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
BODY = {"tool": "email.send", "arguments": {"to": "a@b.c", "subject": "hi"}}


@dataclass(frozen=True)
class Harness:
    client: httpx.AsyncClient
    store: InMemoryApprovalStore
    signer: SessionSigner

    def cookie(self) -> dict[str, str]:
        return {SESSION_COOKIE: self.signer.issue()[0]}

    def call(self) -> dict[str, object]:
        return {**BODY, "idempotency_key": uuid4().hex}


@pytest.fixture
async def api(registry: ToolRegistry) -> AsyncIterator[Harness]:
    store, audit, sealer = InMemoryApprovalStore(), InMemoryAuditLog(), ActionSealer()
    gate = ActionGate(
        engine=PolicyEngine(registry),
        approvals=store,
        audit=audit,
        owner_id=OWNER,
        clock=lambda: NOW,
        sealer=sealer,
    )
    executor = Executor(handlers={}, sealer=sealer, audit=audit, clock=lambda: NOW)
    signer = SessionSigner(SecretStr(TOKEN), ttl=timedelta(hours=1), clock=lambda: NOW)
    app = FastAPI()
    app.include_router(
        build_actions_router(
            gate=gate,
            executor=executor,
            owner_id=OWNER,
            owner_token=SecretStr(TOKEN),
            failures=SlidingWindowLimiter(limit=2, window_seconds=60),
            requests=SlidingWindowLimiter(limit=3, window_seconds=60),
            sessions=signer,
            allowed_hosts=("test",),
        )
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield Harness(client=client, store=store, signer=signer)


async def test_a_session_cookie_can_submit_an_action_with_the_csrf_header(api: Harness) -> None:
    response = await api.client.post(
        "/actions", json=api.call(), cookies=api.cookie(), headers={CSRF_HEADER: "1"}
    )

    assert response.status_code == 202
    assert response.json()["status"] == "pending_approval"


async def test_a_cookie_write_without_the_csrf_header_is_refused(api: Harness) -> None:
    response = await api.client.post("/actions", json=api.call(), cookies=api.cookie())

    assert response.status_code == 403
    assert api.store.requests == {}


async def test_a_cookie_write_from_a_foreign_host_is_refused(api: Harness) -> None:
    response = await api.client.post(
        "/actions",
        json=api.call(),
        cookies=api.cookie(),
        headers={CSRF_HEADER: "1", "host": "evil.example"},
    )

    assert response.status_code == 403
    assert api.store.requests == {}


async def test_a_cookie_write_from_a_foreign_origin_is_refused(api: Harness) -> None:
    response = await api.client.post(
        "/actions",
        json=api.call(),
        cookies=api.cookie(),
        headers={CSRF_HEADER: "1", "origin": "http://evil.example"},
    )

    assert response.status_code == 403
    assert api.store.requests == {}


async def test_execute_by_cookie_needs_the_csrf_header_too(api: Harness) -> None:
    response = await api.client.post(f"/approvals/{uuid4()}/execute", cookies=api.cookie())

    assert response.status_code == 403


async def test_cookie_requests_spend_the_request_budget(api: Harness) -> None:
    headers = {CSRF_HEADER: "1"}
    for _ in range(3):
        sent = await api.client.post(
            "/actions", json=api.call(), cookies=api.cookie(), headers=headers
        )
        assert sent.status_code == 202

    response = await api.client.post(
        "/actions", json=api.call(), cookies=api.cookie(), headers=headers
    )

    assert response.status_code == 429


async def test_repeated_bad_tokens_lock_out_even_a_valid_cookie(api: Harness) -> None:
    for _ in range(2):
        refused = await api.client.post(
            "/actions", json=api.call(), headers={"Authorization": "Bearer wrong"}
        )
        assert refused.status_code == 401

    locked = await api.client.post(
        "/actions", json=api.call(), cookies=api.cookie(), headers={CSRF_HEADER: "1"}
    )

    assert locked.status_code == 429
