"""POST /signals and /workorders: auth, the happy path, refusals, and what never leaves the API."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr

from apps.api.actions import build_actions_router, work_order_approval_check
from apps.api.ratelimit import SlidingWindowLimiter
from apps.api.session import CSRF_HEADER, SESSION_COOKIE, SessionSigner
from apps.api.workorders import build_workorders_router
from packages.orchestrator.memory import InMemoryWorkOrderStore
from packages.orchestrator.models import WorkOrder, WorkOrderStatus
from packages.tools.calls import ToolCall
from tests.unit.test_orchestrator import OWNER, World, build_world

TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
AUTH = {"Authorization": f"Bearer {TOKEN}"}
NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
ADD = {"text": "add task: buy milk"}


@dataclass(frozen=True)
class Harness:
    client: httpx.AsyncClient
    world: World
    signer: SessionSigner
    requests: SlidingWindowLimiter

    def cookie(self) -> dict[str, str]:
        return {SESSION_COOKIE: self.signer.issue()[0]}


@pytest.fixture
async def api() -> AsyncIterator[Harness]:
    world = build_world()
    signer = SessionSigner(SecretStr(TOKEN), ttl=timedelta(hours=1), clock=lambda: NOW)
    requests = SlidingWindowLimiter(limit=40, window_seconds=60)
    app = FastAPI()
    app.include_router(
        build_workorders_router(
            service=world.service,
            owner_token=SecretStr(TOKEN),
            requests=requests,
            sessions=signer,
            allowed_hosts=("test",),
        )
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield Harness(client, world, signer, requests)


async def approve(api: Harness, body: dict[str, Any]) -> None:
    request_id = UUID(body["approval"]["request_id"])
    await api.world.gate.decide(request_id, approver=OWNER, approve=True)


async def test_submit_get_approve_execute_completes(api: Harness) -> None:
    created = await api.client.post("/signals", json=ADD, headers=AUTH)
    assert created.status_code == 201
    body = created.json()
    assert body["status"] == "awaiting_approval"
    assert body["type"] == "create_task"
    assert body["title"] == "buy milk"
    assert body["approval"]["status"] == "pending"
    assert body["receipt"] is None
    assert body["verification"] is None

    early = await api.client.post(f"/workorders/{body['id']}/execute", headers=AUTH)
    assert (early.status_code, early.json()["detail"]) == (409, "approval_pending")

    await approve(api, body)
    done = await api.client.post(f"/workorders/{body['id']}/execute", headers=AUTH)
    assert done.status_code == 200
    detail = done.json()
    assert detail["status"] == "completed"
    assert detail["receipt"]["adapter"] == "fake"
    assert detail["verification"]["status"] == "passed"
    assert detail["approval"]["status"] == "consumed"
    kinds = [e["kind"] for e in detail["history"]]
    assert kinds[0] == "status"
    assert "action_completed" in kinds
    assert "verification" in kinds

    again = await api.client.post(f"/workorders/{body['id']}/execute", headers=AUTH)
    assert (again.status_code, again.json()["detail"]) == (409, "not_awaiting_approval")

    fetched = await api.client.get(f"/workorders/{body['id']}", headers=AUTH)
    assert fetched.json() == detail
    listed = await api.client.get("/workorders", headers=AUTH)
    assert [w["id"] for w in listed.json()] == [body["id"]]
    assert "history" not in listed.json()[0]


async def test_duplicate_signal_is_200_with_the_same_work_order(api: Harness) -> None:
    first = await api.client.post("/signals", json=ADD, headers=AUTH)
    second = await api.client.post("/signals", json=ADD, headers=AUTH)
    assert (first.status_code, second.status_code) == (201, 200)
    assert first.json()["id"] == second.json()["id"]


async def test_unsupported_text_is_blocked_not_an_error(api: Harness) -> None:
    response = await api.client.post("/signals", json={"text": "wire me money"}, headers=AUTH)
    assert response.status_code == 201
    assert (response.json()["status"], response.json()["reason"]) == (
        "blocked",
        "unsupported_request",
    )
    assert response.json()["approval"] is None


@pytest.mark.parametrize(
    "body",
    [{}, {"text": ""}, {"text": "   "}, {"text": "x", "tool": "email.send"}, {"text": "x" * 5000}],
)
async def test_bad_signal_bodies_are_422(api: Harness, body: dict[str, Any]) -> None:
    response = await api.client.post("/signals", json=body, headers=AUTH)
    assert response.status_code == 422


async def test_responses_never_carry_arguments_keys_or_sealed_data(api: Harness) -> None:
    created = await api.client.post("/signals", json=ADD, headers=AUTH)
    body = created.json()
    await approve(api, body)
    done = await api.client.post(f"/workorders/{body['id']}/execute", headers=AUTH)
    text = done.text + created.text
    for forbidden in ("arguments", "sealed", "idempotency_key", "propose:", "Traceback"):
        assert forbidden not in text


async def test_cancel_before_approval(api: Harness) -> None:
    body = (await api.client.post("/signals", json=ADD, headers=AUTH)).json()
    cancelled = await api.client.post(f"/workorders/{body['id']}/cancel", headers=AUTH)
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["approval"]["status"] == "denied"
    again = await api.client.post(f"/workorders/{body['id']}/cancel", headers=AUTH)
    assert (again.status_code, again.json()["detail"]) == (409, "not_cancellable")


async def test_reconcile_refusal_and_unknown_ids(api: Harness) -> None:
    body = (await api.client.post("/signals", json=ADD, headers=AUTH)).json()
    refused = await api.client.post(f"/workorders/{body['id']}/reconcile", headers=AUTH)
    assert (refused.status_code, refused.json()["detail"]) == (409, "not_reconcilable")
    missing = "00000000-0000-0000-0000-000000000000"
    for method, path in (
        ("GET", f"/workorders/{missing}"),
        ("POST", f"/workorders/{missing}/execute"),
        ("POST", f"/workorders/{missing}/cancel"),
        ("POST", f"/workorders/{missing}/reconcile"),
    ):
        gone = await api.client.request(method, path, headers=AUTH)
        assert (gone.status_code, gone.json()["detail"]) == (404, "unknown_work_order")
    bad = await api.client.get("/workorders/not-a-uuid", headers=AUTH)
    assert bad.status_code == 422


async def test_list_filters_by_status(api: Harness) -> None:
    await api.client.post("/signals", json=ADD, headers=AUTH)
    await api.client.post("/signals", json={"text": "nope"}, headers=AUTH)
    blocked = await api.client.get("/workorders", params={"status": "blocked"}, headers=AUTH)
    assert [w["status"] for w in blocked.json()] == ["blocked"]
    invalid = await api.client.get("/workorders", params={"status": "bogus"}, headers=AUTH)
    assert invalid.status_code == 422


# ---- authentication -----------------------------------------------------------------------


async def test_no_credentials_is_401(api: Harness) -> None:
    assert (await api.client.post("/signals", json=ADD)).status_code == 401
    assert (await api.client.get("/workorders")).status_code == 401


async def test_wrong_bearer_is_401(api: Harness) -> None:
    response = await api.client.get("/workorders", headers={"Authorization": "Bearer nope"})
    assert response.status_code == 401


async def test_session_cookie_reads_and_writes_with_csrf(api: Harness) -> None:
    cookie = api.cookie()
    read = await api.client.get("/workorders", cookies=cookie)
    assert read.status_code == 200
    write = await api.client.post("/signals", json=ADD, cookies=cookie, headers={CSRF_HEADER: "1"})
    assert write.status_code == 201


async def test_cookie_write_without_csrf_header_is_403(api: Harness) -> None:
    cookie = api.cookie()
    for path in ("/signals",):
        response = await api.client.post(path, json=ADD, cookies=cookie)
        assert response.status_code == 403
    body = (await api.client.post("/signals", json=ADD, headers=AUTH)).json()
    for action in ("execute", "cancel", "reconcile"):
        denied = await api.client.post(f"/workorders/{body['id']}/{action}", cookies=cookie)
        assert denied.status_code == 403


async def test_cookie_with_a_foreign_host_is_403(api: Harness) -> None:
    response = await api.client.get(
        "/workorders", cookies=api.cookie(), headers={"Host": "evil.example"}
    )
    assert response.status_code == 403


async def test_request_budget_returns_429() -> None:
    world = build_world()
    app = FastAPI()
    app.include_router(
        build_workorders_router(
            service=world.service,
            owner_token=SecretStr(TOKEN),
            requests=SlidingWindowLimiter(limit=2, window_seconds=60),
        )
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        codes = [(await client.get("/workorders", headers=AUTH)).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


async def test_failed_auth_lockout_returns_429() -> None:
    world = build_world()
    failures = SlidingWindowLimiter(limit=2, window_seconds=60)
    app = FastAPI()
    app.include_router(
        build_workorders_router(
            service=world.service, owner_token=SecretStr(TOKEN), failures=failures
        )
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        bad = {"Authorization": "Bearer wrong"}
        codes = [(await client.get("/workorders", headers=bad)).status_code for _ in range(3)]
        locked = await client.get("/workorders", headers=AUTH)
    assert codes == [401, 401, 429]
    assert locked.status_code == 429


async def test_api_is_closed_without_a_configured_token() -> None:
    world = build_world()
    app = FastAPI()
    app.include_router(build_workorders_router(service=world.service, owner_token=None))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/workorders", headers=AUTH)).status_code == 503


async def test_signal_length_cap_is_one_constant_with_a_clear_reason(api: Harness) -> None:
    ok = await api.client.post("/signals", json={"text": "x" * 2000}, headers=AUTH)
    too_long = await api.client.post("/signals", json={"text": "x" * 2001}, headers=AUTH)
    assert ok.status_code == 201
    assert (too_long.status_code, too_long.json()["detail"]) == (422, "signal_too_long")


async def test_a_huge_body_is_rejected_before_it_is_normalized(api: Harness) -> None:
    huge = await api.client.post("/signals", json={"text": "x" * 8001}, headers=AUTH)

    assert huge.status_code == 422
    # A request-model error (a list), not the service's `signal_too_long` string: the text was
    # refused at the boundary, before any normalization work.
    assert isinstance(huge.json()["detail"], list)
    assert (await api.client.get("/workorders", headers=AUTH)).json() == []


async def test_dedupe_key_reused_with_different_text_is_409(api: Harness) -> None:
    first = await api.client.post("/signals", json={**ADD, "dedupe_key": "k"}, headers=AUTH)
    same = await api.client.post("/signals", json={**ADD, "dedupe_key": "k"}, headers=AUTH)
    other = await api.client.post(
        "/signals", json={"text": "add task: other", "dedupe_key": "k"}, headers=AUTH
    )
    assert (first.status_code, same.status_code) == (201, 200)
    assert (other.status_code, other.json()["detail"]) == (409, "dedupe_conflict")


async def test_get_catches_up_with_a_denied_approval(api: Harness) -> None:
    body = (await api.client.post("/signals", json=ADD, headers=AUTH)).json()
    await api.world.gate.decide(UUID(body["approval"]["request_id"]), approver=OWNER, approve=False)

    one = await api.client.get(f"/workorders/{body['id']}", headers=AUTH)
    listed = await api.client.get("/workorders?status=awaiting_approval", headers=AUTH)

    assert (one.json()["status"], one.json()["reason"]) == ("denied", "approval_denied")
    assert one.json()["receipt"] is None
    assert listed.json() == []
    assert api.world.handler_calls == []


async def test_the_generic_execute_route_refuses_a_work_order_approval() -> None:
    w = build_world()
    app = FastAPI()
    app.include_router(
        build_actions_router(
            gate=w.gate,
            executor=w.executor,
            owner_id=OWNER,
            owner_token=SecretStr(TOKEN),
            allowed_hosts=("test",),
            is_work_order_approval=w.store.approval_is_linked,
        )
    )
    app.include_router(
        build_workorders_router(
            service=w.service, owner_token=SecretStr(TOKEN), allowed_hosts=("test",)
        )
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        body = (await client.post("/signals", json=ADD, headers=AUTH)).json()
        request_id = body["approval"]["request_id"]
        await w.gate.decide(UUID(request_id), approver=OWNER, approve=True)

        refused = await client.post(f"/approvals/{request_id}/execute", headers=AUTH)

        assert (refused.status_code, refused.json()["reason"]) == (409, "work_order_approval")
        assert w.handler_calls == []
        assert len(w.tasks.rows) == 0
        still = await client.get(f"/workorders/{body['id']}", headers=AUTH)
        assert (still.json()["status"], still.json()["approval"]["status"]) == (
            "awaiting_approval",
            "approved",
        )
        done = await client.post(f"/workorders/{body['id']}/execute", headers=AUTH)
        assert done.json()["status"] == "completed"
        assert done.json()["receipt"] is not None

        # A cancelled order's approval cannot be spent through the generic route either.
        other = (await client.post("/signals", json={"text": "add task: two"}, headers=AUTH)).json()
        other_id = other["approval"]["request_id"]
        await w.gate.decide(UUID(other_id), approver=OWNER, approve=True)
        await client.post(f"/workorders/{other['id']}/cancel", headers=AUTH)
        spent = await client.post(f"/approvals/{other_id}/execute", headers=AUTH)
        assert spent.status_code == 409
        assert len(w.handler_calls) == 1


class LinkLostStore(InMemoryWorkOrderStore):
    """Dies after the gate parked the approval, before the order was linked to it."""

    async def transition(self, work_order_id: UUID, **kwargs: Any) -> WorkOrder | None:
        if kwargs["to"] is WorkOrderStatus.AWAITING_APPROVAL:
            raise RuntimeError("process died")
        return await super().transition(work_order_id, **kwargs)


def _actions_app(w: World) -> FastAPI:
    app = FastAPI()
    app.include_router(
        build_actions_router(
            gate=w.gate,
            executor=w.executor,
            owner_id=OWNER,
            owner_token=SecretStr(TOKEN),
            allowed_hosts=("test",),
            is_work_order_approval=work_order_approval_check(w.store, w.approvals),
        )
    )
    return app


async def test_the_generic_execute_route_refuses_an_approval_whose_link_was_never_written() -> None:
    w = build_world(store=LinkLostStore())
    with pytest.raises(RuntimeError):
        await w.service.submit_signal(ADD["text"])
    (request,) = w.approvals.requests.values()
    assert await w.store.approval_is_linked(request.id) is False
    await w.gate.decide(request.id, approver=OWNER, approve=True)

    transport = httpx.ASGITransport(app=_actions_app(w))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        refused = await client.post(f"/approvals/{request.id}/execute", headers=AUTH)
        unknown = await client.post(f"/approvals/{uuid4()}/execute", headers=AUTH)

    assert (refused.status_code, refused.json()["reason"]) == (409, "work_order_approval")
    assert unknown.status_code == 404
    assert w.handler_calls == []
    assert len(w.tasks.rows) == 0


async def test_an_approval_with_another_key_still_executes_through_the_generic_route() -> None:
    w = build_world()
    await w.service.submit_signal(ADD["text"])
    call = ToolCall(
        tool="fake.tasks.create", arguments={"title": "other"}, idempotency_key="not-a-step-key"
    )
    outcome = await w.gate.submit(call, requested_by=OWNER)
    assert outcome.request is not None
    await w.gate.decide(outcome.request.id, approver=OWNER, approve=True)

    transport = httpx.ASGITransport(app=_actions_app(w))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        done = await client.post(f"/approvals/{outcome.request.id}/execute", headers=AUTH)

    # The test gate has no argument cipher, so the gate itself refuses; what matters is that
    # the work-order guard did not (it would say `work_order_approval`).
    assert done.json()["reason"] == "arguments_unavailable"


async def test_memory_store_has_step_matches_tool_and_key() -> None:
    w = build_world()
    order, _ = await w.service.submit_signal(ADD["text"])
    (step,) = await w.store.steps(order.id)
    assert await w.store.has_step(step.tool, step.idempotency_key)
    assert not await w.store.has_step(step.tool, "other")
    assert not await w.store.has_step("notes.create", step.idempotency_key)
