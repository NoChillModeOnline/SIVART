"""Owner routes for proposals: approving one parks an ordinary approval request (ADR 0009)."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from pydantic import BaseModel

from apps.api.actions import build_actions_router
from apps.api.proposals import build_proposals_router
from packages.policy.approvals import ApprovalStatus
from packages.policy.crypto import ArgumentCipher
from packages.policy.engine import PolicyEngine
from packages.policy.executor import Executor
from packages.policy.gate import ActionGate
from packages.policy.memory import InMemoryApprovalStore, InMemoryAuditLog
from packages.policy.seal import ActionSealer
from packages.runs.memory import InMemoryProposalStore
from packages.runs.proposals import Proposal, ProposalSink, ProposalStatus
from packages.tools.obsidian import OBSIDIAN_WRITE
from packages.tools.registry import ToolRegistry
from tests.fakes import owner_access

OWNER = "travis"
TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
AUTH = {"Authorization": f"Bearer {TOKEN}"}
START = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
NOTE = {"path": "Status.md", "content": "hello", "mode": "create"}


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now


class TamperableStore(InMemoryProposalStore):
    """Lets a test swap a stored ciphertext, as an attacker with table access might."""

    def tamper(self, proposal_id: UUID, sealed: str) -> None:
        stored = self._proposals[proposal_id]
        self._proposals[proposal_id] = stored.model_copy(update={"sealed_arguments": sealed})


class Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[dict[str, Any], str | None]] = []

    async def __call__(self, arguments: BaseModel, idempotency_key: str | None) -> dict[str, Any]:
        self.calls.append((arguments.model_dump(), idempotency_key))
        return {"written": True}


@dataclass
class Harness:
    client: httpx.AsyncClient
    store: TamperableStore
    sink: ProposalSink
    approvals: InMemoryApprovalStore
    handler: Recorder
    clock: Clock

    async def proposed(self, arguments: dict[str, Any] | None = None) -> Proposal:
        run_id = uuid4()
        parked = await self.sink.park(
            run_id=run_id, root_run_id=run_id, tool="obsidian.write", arguments=arguments or NOTE
        )
        await self.sink.release(run_id)
        found = await self.store.get(parked.id)
        assert found is not None
        return found


def build(
    *, proposal_cipher: bool = True, gate_tools: bool = True, route_cipher: bool = True
) -> tuple[FastAPI, Harness]:
    key = Fernet.generate_key().decode()
    clock = Clock()
    registry = ToolRegistry([OBSIDIAN_WRITE] if gate_tools else [])
    audit, sealer, handler = InMemoryAuditLog(), ActionSealer(), Recorder()
    approvals = InMemoryApprovalStore()
    gate = ActionGate(
        engine=PolicyEngine(registry),
        approvals=approvals,
        audit=audit,
        owner_id=OWNER,
        cipher=ArgumentCipher(key),
        sealer=sealer,
        clock=clock,
    )
    executor = Executor(
        handlers={"obsidian.write": handler}, sealer=sealer, audit=audit, clock=clock
    )
    store = TamperableStore()
    sink = ProposalSink(
        store=store,
        registry=ToolRegistry([OBSIDIAN_WRITE]),
        cipher=ArgumentCipher(key) if proposal_cipher else None,
        clock=clock,
    )
    app = FastAPI()
    access = owner_access()
    app.include_router(
        build_proposals_router(
            access=access,
            store=store,
            gate=gate,
            registry=registry,
            cipher=ArgumentCipher(key) if route_cipher else None,
            owner_id=OWNER,
            clock=clock,
        )
    )
    app.include_router(
        build_actions_router(access=access, gate=gate, executor=executor, owner_id=OWNER)
    )
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
    return app, Harness(client, store, sink, approvals, handler, clock)


@pytest.fixture
async def api() -> AsyncIterator[Harness]:
    _, harness = build()
    async with harness.client:
        yield harness


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/proposals"),
        ("GET", f"/proposals/{uuid4()}"),
        ("POST", f"/proposals/{uuid4()}/approve"),
        ("POST", f"/proposals/{uuid4()}/reject"),
    ],
)
async def test_routes_need_the_owner(api: Harness, method: str, path: str) -> None:
    response = await api.client.request(method, path)
    assert response.status_code == 401


async def test_only_released_proposals_are_listed_as_proposed(api: Harness) -> None:
    run_id = uuid4()
    held = await api.sink.park(
        run_id=run_id, root_run_id=run_id, tool="obsidian.write", arguments=NOTE
    )
    shown = await api.proposed({**NOTE, "path": "Other.md"})

    response = await api.client.get("/proposals", headers=AUTH, params={"status": "proposed"})

    assert response.status_code == 200
    assert [p["id"] for p in response.json()] == [str(shown.id)]
    assert str(held.id) not in response.text


async def test_a_listing_carries_redacted_arguments_and_never_the_ciphertext(
    api: Harness,
) -> None:
    proposal = await api.proposed()
    assert proposal.sealed_arguments is not None

    body = (await api.client.get(f"/proposals/{proposal.id}", headers=AUTH)).json()

    assert body["arguments_redacted"] == NOTE
    assert "sealed_arguments" not in body
    assert proposal.sealed_arguments not in (await api.client.get("/proposals", headers=AUTH)).text


async def test_approving_parks_an_approved_request_that_runs_once(api: Harness) -> None:
    proposal = await api.proposed()

    response = await api.client.post(f"/proposals/{proposal.id}/approve", headers=AUTH)

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "approved"
    request_id = UUID(body["approval_request_id"])
    request = await api.approvals.get(request_id)
    assert request is not None
    assert request.status is ApprovalStatus.APPROVED
    assert request.requested_by == f"run:{proposal.run_id}"
    assert request.idempotency_key == proposal.idempotency_key
    assert api.handler.calls == []  # approving runs nothing

    executed = await api.client.post(f"/approvals/{request_id}/execute", headers=AUTH)
    again = await api.client.post(f"/approvals/{request_id}/execute", headers=AUTH)

    assert executed.status_code == 200
    assert again.status_code != 200
    assert api.handler.calls == [(NOTE, proposal.idempotency_key)]
    stored = await api.store.get(proposal.id)
    assert stored is not None
    assert stored.sealed_arguments is None


async def test_rejecting_creates_no_request(api: Harness) -> None:
    proposal = await api.proposed()

    response = await api.client.post(f"/proposals/{proposal.id}/reject", headers=AUTH)

    assert response.status_code == 200
    assert response.json()["status"] == "rejected"
    assert response.json()["approval_request_id"] is None
    assert list(api.approvals.requests.values()) == []


@pytest.mark.parametrize("first", ["approve", "reject"])
@pytest.mark.parametrize("second", ["approve", "reject"])
async def test_a_proposal_is_decided_once(api: Harness, first: str, second: str) -> None:
    proposal = await api.proposed()
    await api.client.post(f"/proposals/{proposal.id}/{first}", headers=AUTH)

    response = await api.client.post(f"/proposals/{proposal.id}/{second}", headers=AUTH)

    assert response.status_code == 409
    assert response.json()["detail"] == "not_proposed"


async def test_a_held_proposal_cannot_be_decided(api: Harness) -> None:
    run_id = uuid4()
    held = await api.sink.park(
        run_id=run_id, root_run_id=run_id, tool="obsidian.write", arguments=NOTE
    )

    for action in ("approve", "reject"):
        response = await api.client.post(f"/proposals/{held.id}/{action}", headers=AUTH)
        assert response.status_code == 409
        assert response.json()["detail"] == "not_proposed"
    assert list(api.approvals.requests.values()) == []


async def test_an_unknown_proposal_is_404(api: Harness) -> None:
    response = await api.client.post(f"/proposals/{uuid4()}/approve", headers=AUTH)
    assert response.status_code == 404
    assert response.json()["detail"] == "unknown_proposal"


async def test_a_lapsed_proposal_expires_and_cannot_be_approved(api: Harness) -> None:
    proposal = await api.proposed()
    api.clock.now = START + timedelta(days=8)

    response = await api.client.post(f"/proposals/{proposal.id}/approve", headers=AUTH)

    assert response.status_code == 409
    assert response.json()["detail"] == "expired"
    stored = await api.store.get(proposal.id)
    assert stored is not None
    assert stored.status is ProposalStatus.EXPIRED
    assert stored.sealed_arguments is None
    listed = (await api.client.get("/proposals", headers=AUTH)).json()
    assert [p["status"] for p in listed] == ["expired"]


async def test_tampered_arguments_are_refused(api: Harness) -> None:
    proposal = await api.proposed()
    other = await api.proposed({**NOTE, "content": "something else"})
    # Swap in another proposal's ciphertext: the fingerprint no longer matches what was shown.
    stored = await api.store.get(proposal.id)
    assert stored is not None
    assert other.sealed_arguments is not None
    api.store.tamper(stored.id, other.sealed_arguments)

    response = await api.client.post(f"/proposals/{proposal.id}/approve", headers=AUTH)

    assert response.status_code == 409
    assert response.json()["detail"] == "fingerprint_mismatch"
    assert list(api.approvals.requests.values()) == []


async def test_a_ciphertext_from_another_key_is_unreadable(api: Harness) -> None:
    proposal = await api.proposed()
    stranger = ArgumentCipher(Fernet.generate_key().decode()).seal(NOTE)
    api.store.tamper(proposal.id, stranger)

    response = await api.client.post(f"/proposals/{proposal.id}/approve", headers=AUTH)

    assert response.json()["detail"] == "arguments_unreadable"


async def test_without_the_key_nothing_is_approved() -> None:
    _, harness = build(route_cipher=False)
    async with harness.client:
        proposal = await harness.proposed()
        response = await harness.client.post(f"/proposals/{proposal.id}/approve", headers=AUTH)

    assert response.status_code == 409
    assert response.json()["detail"] == "arguments_unavailable"


async def test_a_tool_the_gate_no_longer_has_is_unavailable_and_stays_proposed() -> None:
    _, harness = build(gate_tools=False)
    async with harness.client:
        proposal = await harness.proposed()
        response = await harness.client.post(f"/proposals/{proposal.id}/approve", headers=AUTH)
        stored = await harness.store.get(proposal.id)

    assert response.json()["detail"] == "tool_unavailable"
    assert stored is not None
    assert stored.status is ProposalStatus.PROPOSED


async def test_a_race_lost_after_parking_denies_the_request(api: Harness) -> None:
    proposal = await api.proposed()
    real_transition = api.store.transition

    async def decided_elsewhere(updated: Proposal, *, expected: ProposalStatus) -> bool:
        await real_transition(
            updated.model_copy(
                update={"status": ProposalStatus.REJECTED, "approval_request_id": None}
            ),
            expected=expected,
        )
        return False

    api.store.transition = decided_elsewhere  # type: ignore[method-assign]
    response = await api.client.post(f"/proposals/{proposal.id}/approve", headers=AUTH)

    assert response.status_code == 409
    assert response.json()["detail"] == "not_proposed"
    [request] = list(api.approvals.requests.values())
    assert request.status is ApprovalStatus.DENIED
    assert api.handler.calls == []
