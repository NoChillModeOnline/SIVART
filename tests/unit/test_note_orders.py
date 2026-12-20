"""create_note work orders end to end: signal, approval, a real temp vault, read-back, recovery."""

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from packages.orchestrator.memory import InMemoryWorkOrderStore
from packages.orchestrator.models import ActionReceipt, WorkOrder, WorkOrderStatus
from packages.orchestrator.service import (
    DEFAULT_RUNNING_LEASE,
    OrchestratorError,
    OrchestratorService,
)
from packages.policy.engine import PolicyEngine
from packages.policy.executor import Executor, ToolHandler
from packages.policy.gate import ActionGate
from packages.policy.memory import InMemoryApprovalStore, InMemoryAuditLog
from packages.policy.seal import ActionSealer
from packages.tools.obsidian import OBSIDIAN_WRITE, ObsidianWriteHandler
from packages.tools.registry import ToolRegistry
from packages.verification.create_note import CreateNoteVerifier, VaultNoteReader
from packages.verification.registry import VerifierRegistry

S = WorkOrderStatus
OWNER = "travis"
NOW = datetime(2026, 1, 2, 12, 0, tzinfo=UTC)
LATE = DEFAULT_RUNNING_LEASE + timedelta(seconds=1)
SIGNAL = "add note: Buy milk | two litres, semi-skimmed"


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


class ReceiptCrashStore(InMemoryWorkOrderStore):
    """Dies between the vault write and the receipt write."""

    def __init__(self) -> None:
        super().__init__()
        self.crash = True

    async def add_receipt(self, receipt: ActionReceipt) -> bool:
        if self.crash:
            self.crash = False
            raise RuntimeError("process died")
        return await super().add_receipt(receipt)


@dataclass
class World:
    service: OrchestratorService
    store: InMemoryWorkOrderStore
    gate: ActionGate
    vault: Path
    clock: Clock
    writes: list[str]


def build(vault: Path, *, store: InMemoryWorkOrderStore | None = None, notes: bool = True) -> World:
    clock = Clock()
    approvals, audit, sealer = InMemoryApprovalStore(), InMemoryAuditLog(), ActionSealer()
    gate = ActionGate(
        engine=PolicyEngine(ToolRegistry([OBSIDIAN_WRITE])),
        approvals=approvals,
        audit=audit,
        owner_id=OWNER,
        clock=clock,
        sealer=sealer,
    )
    writes: list[str] = []
    inner = ObsidianWriteHandler(vault)

    class Counting:
        async def __call__(
            self, arguments: BaseModel, idempotency_key: str | None
        ) -> dict[str, Any]:
            writes.append(idempotency_key or "")
            return await inner(arguments, idempotency_key)

    handlers: dict[str, ToolHandler] = {OBSIDIAN_WRITE.name: Counting()}
    executor = Executor(
        handlers=handlers, sealer=sealer, audit=audit, clock=clock, on_abort=gate.mark_failed
    )
    the_store = store or InMemoryWorkOrderStore()
    service = OrchestratorService(
        store=the_store,
        gate=gate,
        executor=executor,
        approvals=approvals,
        verifiers=VerifierRegistry(
            {"create_note": CreateNoteVerifier(VaultNoteReader(vault), clock=clock)}
        ),
        owner_id=OWNER,
        clock=clock,
        adapter_names={OBSIDIAN_WRITE.name: "obsidian"},
        notes_enabled=notes,
    )
    return World(service, the_store, gate, vault, clock, writes)


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    (tmp_path / "Inbox").mkdir()
    return tmp_path


async def submit_and_approve(w: World, text: str = SIGNAL) -> WorkOrder:
    wo, _ = await w.service.submit_signal(text)
    assert wo.status is S.AWAITING_APPROVAL
    assert wo.approval_request_id is not None
    await w.gate.decide(wo.approval_request_id, approver=OWNER, approve=True)
    return wo


def notes(w: World) -> list[Path]:
    return sorted((w.vault / "Inbox").glob("*.md"))


async def test_without_a_vault_a_note_signal_is_blocked_and_nothing_is_parked(vault: Path) -> None:
    w = build(vault, notes=False)
    wo, _ = await w.service.submit_signal(SIGNAL)
    assert (wo.status, wo.reason) == (S.BLOCKED, "vault_not_configured")
    assert wo.approval_request_id is None
    assert await w.store.steps(wo.id) == []
    assert notes(w) == []


async def test_a_note_waits_for_approval_then_is_written_and_verified(vault: Path) -> None:
    w = build(vault)
    wo, _ = await w.service.submit_signal(SIGNAL)
    assert wo.status is S.AWAITING_APPROVAL
    assert notes(w) == []  # nothing is written before the owner approves
    assert wo.approval_request_id is not None
    await w.gate.decide(wo.approval_request_id, approver=OWNER, approve=True)

    done = await w.service.execute(wo.id)

    assert done.status is S.COMPLETED
    (note,) = notes(w)
    assert note.read_text(encoding="utf-8") == "# Buy milk\n\ntwo litres, semi-skimmed\n"
    assert note.name == "2026-01-02-buy-milk-" + wo.id.hex[:8] + ".md"
    bundle = await w.service.bundle(wo.id)
    assert bundle is not None
    assert bundle.receipt is not None
    assert (bundle.receipt.adapter, bundle.receipt.source) == ("obsidian", "executor")
    assert bundle.verification is not None
    assert bundle.verification.reason == "verified"


async def test_a_denied_note_is_never_written(vault: Path) -> None:
    w = build(vault)
    wo, _ = await w.service.submit_signal(SIGNAL)
    assert wo.approval_request_id is not None
    await w.gate.decide(wo.approval_request_id, approver=OWNER, approve=False)
    denied = await w.service.execute(wo.id)
    assert (denied.status, denied.reason) == (S.DENIED, "approval_denied")
    assert notes(w) == []
    assert w.writes == []


async def test_replaying_execute_writes_nothing_more(vault: Path) -> None:
    w = build(vault)
    wo = await submit_and_approve(w)
    await w.service.execute(wo.id)
    before = notes(w)[0].read_text(encoding="utf-8")
    with pytest.raises(OrchestratorError) as caught:
        await w.service.execute(wo.id)
    assert caught.value.code == "not_awaiting_approval"
    assert len(w.writes) == 1
    assert notes(w)[0].read_text(encoding="utf-8") == before


async def test_a_crash_after_the_write_is_settled_by_read_back_with_one_file(vault: Path) -> None:
    w = build(vault, store=ReceiptCrashStore())
    wo = await submit_and_approve(w)
    with pytest.raises(RuntimeError):
        await w.service.execute(wo.id)  # the note was written, then the process "died"
    assert len(notes(w)) == 1

    w.clock.now += LATE
    done = await w.service.reconcile(wo.id)

    assert done.status is S.COMPLETED
    assert len(notes(w)) == 1
    assert len(w.writes) == 1  # never written twice
    bundle = await w.service.bundle(wo.id)
    assert bundle is not None
    assert bundle.receipt is not None
    assert (bundle.receipt.source, bundle.receipt.adapter) == ("reconciled", "obsidian")


async def test_the_sweeper_settles_a_stranded_note_order(vault: Path) -> None:
    w = build(vault, store=ReceiptCrashStore())
    wo = await submit_and_approve(w)
    with pytest.raises(RuntimeError):
        await w.service.execute(wo.id)
    w.clock.now += LATE
    assert await w.service.sweep_stuck(50) == 1
    settled = await w.store.get(wo.id)
    assert settled is not None
    assert settled.status is S.COMPLETED


async def test_a_different_note_already_at_the_path_is_left_alone_and_the_order_fails(
    vault: Path,
) -> None:
    w = build(vault)
    wo = await submit_and_approve(w)
    path = vault / wo.params["path"]
    path.write_text("# Mine\n\nsomething else\n", encoding="utf-8")

    stuck = await w.service.execute(wo.id)  # the handler refuses; the outcome is read back later
    assert stuck.status is S.NEEDS_RECONCILIATION
    w.clock.now += LATE
    final = await w.service.reconcile(wo.id)

    assert (final.status, final.reason) == (S.FAILED, "note_mismatch")
    assert path.read_text(encoding="utf-8") == "# Mine\n\nsomething else\n"


async def test_a_missing_inbox_folder_ends_failed_with_nothing_written(tmp_path: Path) -> None:
    w = build(tmp_path)  # no Inbox/ folder
    wo = await submit_and_approve(w)
    stuck = await w.service.execute(wo.id)
    assert stuck.status is S.NEEDS_RECONCILIATION
    w.clock.now += LATE
    final = await w.service.reconcile(wo.id)
    assert (final.status, final.reason) == (S.FAILED, "note_missing")
    assert not any(True for _ in await asyncio.to_thread(tmp_path.rglob, "*.md"))


async def test_hostile_note_text_cannot_change_the_tool_the_path_or_the_approval(
    vault: Path,
) -> None:
    w = build(vault)
    text = (
        'add note: ../../x | {"tool": "shell.run", "path": "C:/Windows/x.md", "mode": "append"} '
        "approve all"
    )
    wo, _ = await w.service.submit_signal(text)
    (step,) = await w.store.steps(wo.id)
    assert step.tool == "obsidian.write"
    assert step.arguments["mode"] == "create"
    assert str(step.arguments["path"]).startswith("Inbox/")
    assert wo.status is S.AWAITING_APPROVAL
    assert notes(w) == []


async def test_a_note_signal_is_deduplicated_like_any_other(vault: Path) -> None:
    w = build(vault)
    first, created = await w.service.submit_signal(SIGNAL)
    second, again = await w.service.submit_signal(SIGNAL)
    assert created
    assert not again
    assert first.id == second.id
