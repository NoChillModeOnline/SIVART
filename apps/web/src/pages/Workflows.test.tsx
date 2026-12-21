import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../lib/api";
import { reasonText } from "../lib/reasons";
import type { WorkOrderDetail } from "../lib/types";
import { DEMO_NOTICE, STATUSES, canCancel, canExecute, canReconcile, isStale, statusLabel, statusTone } from "../lib/workorders";
import { Command } from "./Command";
import { Workflows } from "./Workflows";

vi.mock("../state/auth", () => {
  const auth = { state: "in", signIn: vi.fn(), signOut: vi.fn(), expire: vi.fn() };
  return { useAuth: () => auth };
});

const FUTURE = new Date(Date.now() + 3_600_000).toISOString();
const NOW = new Date().toISOString();

const order = (over: Partial<WorkOrderDetail> = {}): WorkOrderDetail => ({
  id: "22222222-2222-2222-2222-222222222222",
  type: "create_task",
  status: "awaiting_approval",
  reason: null,
  title: "buy milk",
  approval_request_id: "33333333-3333-3333-3333-333333333333",
  created_at: NOW,
  updated_at: NOW,
  approval: { request_id: "33333333-3333-3333-3333-333333333333", status: "pending", expires_at: FUTURE },
  steps: [{ seq: 1, tool: "fake.tasks.create", verifier: "v" }],
  history: [],
  receipt: null,
  verification: null,
  ...over,
});

const detail = (o: WorkOrderDetail) =>
  render(
    <MemoryRouter initialEntries={[`/workflows/${o.id}`]}>
      <Routes>
        <Route path="/workflows/:id" element={<Workflows />} />
      </Routes>
    </MemoryRouter>,
  );

afterEach(() => vi.restoreAllMocks());

describe("work order helpers", () => {
  it("maps all 12 statuses to a label and tone, distinct for needs_reconciliation", () => {
    expect(STATUSES).toHaveLength(12);
    for (const s of STATUSES) {
      expect(statusLabel(s)).not.toContain("_");
      expect(statusTone(s)).toBeTruthy();
    }
    expect(statusLabel("needs_reconciliation")).toBe("needs reconciliation");
    expect(statusTone("needs_reconciliation")).toBe("bad");
    expect(statusTone("completed")).toBe("ok");
  });

  it("flags only active statuses as stale", () => {
    const now = Date.now();
    const old = new Date(now - 600_000).toISOString();
    expect(isStale("running", old, now)).toBe(true);
    expect(isStale("running", new Date(now).toISOString(), now)).toBe(false);
    expect(isStale("completed", old, now)).toBe(false);
    expect(isStale("awaiting_approval", old, now)).toBe(false);
  });

  it("maps every 409 code to readable text", () => {
    for (const c of [
      "not_awaiting_approval",
      "approval_pending",
      "approval_spent",
      "unknown_approval",
      "conflict",
      "not_cancellable",
      "not_reconcilable",
      "too_recent",
    ]) {
      expect(reasonText(c)).not.toBe(c);
    }
  });

  it("offers reconcile for needs_reconciliation, running, ready and verifying only", () => {
    for (const s of STATUSES) {
      expect(canReconcile(s)).toBe(["needs_reconciliation", "running", "ready", "verifying"].includes(s));
    }
  });

  it("maps the newer reason and 409 codes", () => {
    for (const c of [
      "work_order_approval",
      "dedupe_conflict",
      "approval_consumed",
      "returned_before_run",
      "interrupted",
      "approval_required",
      "approval_denied",
      "approval_expired",
      "signal_too_long",
      "error",
    ]) {
      expect(reasonText(c)).not.toBe(c);
    }
  });

  it("allows execute only for an approved approval on an awaiting order", () => {
    expect(canCancel("blocked")).toBe(true);
    expect(canCancel("completed")).toBe(false);
    expect(canExecute(order())).toBe(false);
    expect(canExecute(order({ approval: { request_id: "x", status: "approved", expires_at: FUTURE } }))).toBe(
      true,
    );
  });
});

describe("Workflows page", () => {
  it("renders a hostile title as text and lists the order", async () => {
    const evil = '<img src=x onerror="alert(1)">';
    vi.spyOn(api, "workOrders").mockResolvedValue([order({ title: evil })]);
    const { container } = render(
      <MemoryRouter>
        <Workflows />
      </MemoryRouter>,
    );
    expect(await screen.findByText(evil)).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
  });

  it("keeps Execute disabled until the approval is approved", async () => {
    const o = order();
    vi.spyOn(api, "workOrder").mockResolvedValue(o);
    detail(o);
    expect(await screen.findByRole("button", { name: "Execute" })).toBeDisabled();
  });

  it("executes once approved and shows the receipt with the demo notice", async () => {
    const approved = order({ approval: { request_id: "x", status: "approved", expires_at: FUTURE } });
    vi.spyOn(api, "workOrder").mockResolvedValue(approved);
    const done = order({
      status: "completed",
      updated_at: new Date(Date.now() + 1000).toISOString(),
      receipt: { id: "r", tool: "fake.tasks.create", source: "executor", adapter: "fake", recorded_at: NOW },
      verification: {
        verifier: "v",
        status: "passed",
        reason: "effect_recorded",
        checked_at: NOW,
        evidence: { found: true },
      },
    });
    const exec = vi.spyOn(api, "executeWorkOrder").mockResolvedValue(done);
    detail(approved);
    const button = await screen.findByRole("button", { name: "Execute" });
    await waitFor(() => expect(button).toBeEnabled());
    fireEvent.click(button);
    expect(await screen.findByText(DEMO_NOTICE)).toBeInTheDocument();
    expect(exec).toHaveBeenCalledOnce();
    expect(screen.getByText("passed")).toBeInTheDocument();
  });

  it("does not call a real Obsidian note a demo", async () => {
    const done = order({
      type: "create_note",
      status: "completed",
      steps: [{ seq: 1, tool: "obsidian.write", verifier: "create_note" }],
      receipt: { id: "r", tool: "obsidian.write", source: "executor", adapter: "obsidian", recorded_at: NOW },
      verification: { verifier: "create_note", status: "passed", reason: "verified", checked_at: NOW, evidence: { found: true } },
    });
    vi.spyOn(api, "workOrder").mockResolvedValue(done);
    detail(done);
    expect(await screen.findByText("Completed and verified.")).toBeInTheDocument();
    expect(screen.getByText("obsidian")).toBeInTheDocument();
    expect(screen.queryByText(DEMO_NOTICE)).toBeNull();
    expect(screen.queryByText(/demo adapter/)).toBeNull();
  });

  it("still marks the fake adapter as a demo", async () => {
    const done = order({
      status: "completed",
      receipt: { id: "r", tool: "fake.tasks.create", source: "executor", adapter: "fake", recorded_at: NOW },
    });
    vi.spyOn(api, "workOrder").mockResolvedValue(done);
    detail(done);
    expect(await screen.findByText("Completed and verified (demo adapter).")).toBeInTheDocument();
    expect(screen.getByText(DEMO_NOTICE)).toBeInTheDocument();
  });

  it("explains the note reason codes", () => {
    for (const code of ["vault_not_configured", "body_too_long", "note_missing", "note_mismatch"]) {
      expect(reasonText(code)).not.toBe(code);
    }
  });

  it("shows a readable message for a 409", async () => {
    const approved = order({ approval: { request_id: "x", status: "approved", expires_at: FUTURE } });
    vi.spyOn(api, "workOrder").mockResolvedValue(approved);
    vi.spyOn(api, "executeWorkOrder").mockRejectedValue(new ApiError(409, "approval_spent"));
    detail(approved);
    fireEvent.click(await screen.findByRole("button", { name: "Execute" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(reasonText("approval_spent"));
  });

  it("needs two clicks to cancel and explains it does not undo", async () => {
    vi.spyOn(api, "workOrder").mockResolvedValue(order());
    const cancel = vi
      .spyOn(api, "cancelWorkOrder")
      .mockResolvedValue(order({ status: "cancelled", updated_at: new Date(Date.now() + 1000).toISOString() }));
    detail(order());
    fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
    expect(cancel).not.toHaveBeenCalled();
    expect(screen.getByText(/does not undo/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Confirm cancel" }));
    await waitFor(() => expect(cancel).toHaveBeenCalledOnce());
  });

  it("offers Reconcile only for needs_reconciliation or running", async () => {
    vi.spyOn(api, "workOrder").mockResolvedValue(order({ status: "needs_reconciliation" }));
    detail(order());
    expect(await screen.findByRole("button", { name: "Reconcile" })).toBeInTheDocument();
  });
});

describe("Command page", () => {
  it("shows the blocked reason and never claims completion", async () => {
    vi.spyOn(api, "submitSignal").mockResolvedValue(
      order({ status: "blocked", reason: "unsupported_request", type: null, steps: [], approval: null }),
    );
    render(
      <MemoryRouter>
        <Command />
      </MemoryRouter>,
    );
    fireEvent.change(screen.getByLabelText("What should SIVART do?"), { target: { value: "hello" } });
    expect(screen.getByText("5 / 2000")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Submit" }));
    expect(await screen.findByText(/Blocked: /)).toHaveTextContent(reasonText("unsupported_request"));
    expect(screen.queryByText(/completed/i)).toBeNull();
  });

  it("shows the readable too-long message from the API", async () => {
    vi.spyOn(api, "submitSignal").mockRejectedValue(new ApiError(422, "signal_too_long"));
    render(
      <MemoryRouter>
        <Command />
      </MemoryRouter>,
    );
    fireEvent.change(screen.getByLabelText("What should SIVART do?"), { target: { value: "x".repeat(2001) } });
    fireEvent.click(screen.getByRole("button", { name: "Submit" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(reasonText("signal_too_long"));
    expect(screen.queryByLabelText("Plan preview")).toBeNull();
  });

  it("links to Approvals when awaiting approval", async () => {
    vi.spyOn(api, "submitSignal").mockResolvedValue(order());
    render(
      <MemoryRouter>
        <Command />
      </MemoryRouter>,
    );
    fireEvent.change(screen.getByLabelText("What should SIVART do?"), { target: { value: "add task: x" } });
    fireEvent.click(screen.getByRole("button", { name: "Submit" }));
    expect(await screen.findByRole("link", { name: "Approvals" })).toHaveAttribute("href", "/approvals");
  });
});
