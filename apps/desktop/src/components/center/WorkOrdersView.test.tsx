import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ipc } from "../../lib/ipc";
import type { WorkOrderDetail, WorkOrderStatus, WorkOrderSummary } from "../../lib/types";
import { useWorkOrdersStore } from "../../store/useWorkOrdersStore";
import { WorkOrdersView } from "./WorkOrdersView";

const iso = (minsAgo: number) => new Date(Date.now() - minsAgo * 60_000).toISOString();
const summary = (id: string, status: WorkOrderStatus, title: string, extra: Partial<WorkOrderSummary> = {}): WorkOrderSummary => ({
  id, type: "create_task", status, reason: null, title, approval_request_id: null,
  created_at: iso(30), updated_at: iso(1), ...extra,
});
const detail = (s: WorkOrderSummary, approval: string | null = null): WorkOrderDetail => ({
  ...s,
  approval: approval === null ? null : { request_id: "r1", status: approval, expires_at: iso(-60) },
  steps: [{ seq: 1, tool: "fake.tasks.create", verifier: "create_task" }],
  history: [{ seq: 1, kind: "status", from_status: null, to_status: "captured", reason: null, at: iso(30) }],
  receipt: null, verification: null,
});

const waiting = summary("a1", "awaiting_approval", "Buy milk");
const stuck = summary("b2", "needs_reconciliation", "Pay rent", { reason: "interrupted", updated_at: iso(18) });
const done = summary("c3", "completed", "Call dentist");

beforeEach(() => {
  useWorkOrdersStore.setState({ orders: [], loaded: false, error: null });
});
afterEach(() => vi.restoreAllMocks());

function list(...orders: WorkOrderSummary[]) {
  vi.spyOn(ipc, "workOrders").mockResolvedValue(orders);
}

describe("WorkOrdersView list", () => {
  it("says so when there are no work orders, and never before the first answer", async () => {
    list();
    render(<WorkOrdersView />);
    expect(screen.queryByText(/No work orders yet/)).toBeNull();
    expect(await screen.findByText(/No work orders yet/)).toBeInTheDocument();
  });

  it("lists each order with its status spelled out, and marks a stuck one stale", async () => {
    list(waiting, stuck, done);
    render(<WorkOrdersView />);
    const rows = within(await screen.findByRole("list", { name: "Work orders" })).getAllByRole("button");
    expect(rows).toHaveLength(3);
    expect(within(rows[0]!).getByText("awaiting approval")).toBeInTheDocument();
    expect(within(rows[1]!).getByText("needs reconciliation")).toBeInTheDocument();
    expect(within(rows[2]!).getByText("completed")).toBeInTheDocument();
    list(summary("d4", "running", "Slow", { updated_at: iso(10) }));
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(await screen.findByText("stale")).toBeInTheDocument();
  });

  it("filters to the orders that need action", async () => {
    list(waiting, done);
    render(<WorkOrdersView />);
    await screen.findByText("Buy milk");
    fireEvent.change(screen.getByLabelText("Filter"), { target: { value: "needs_action" } });
    expect(screen.getByText("Buy milk")).toBeInTheDocument();
    expect(screen.queryByText("Call dentist")).toBeNull();
    fireEvent.change(screen.getByLabelText("Filter"), { target: { value: "finished" } });
    expect(screen.queryByText("Buy milk")).toBeNull();
    expect(screen.getByText("Call dentist")).toBeInTheDocument();
  });

  it("renders a hostile title as text, never as markup", async () => {
    list(summary("e5", "completed", "<img src=x onerror=alert(1)><b>bold</b>"));
    const { container } = render(<WorkOrdersView />);
    expect(await screen.findByText("<img src=x onerror=alert(1)><b>bold</b>")).toBeInTheDocument();
    expect(container.querySelector("img, b")).toBeNull();
  });

  it("keeps the earlier list and says it is stale when a refresh fails", async () => {
    list(waiting);
    render(<WorkOrdersView />);
    await screen.findByText("Buy milk");
    vi.spyOn(ipc, "workOrders").mockRejectedValue("unreachable");
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/Stale: the last refresh failed/);
    expect(screen.getByText("Buy milk")).toBeInTheDocument();
  });

  it("shows an error and no sample rows when the first load fails", async () => {
    vi.spyOn(ipc, "workOrders").mockRejectedValue("unauthorized");
    render(<WorkOrdersView />);
    expect(await screen.findByRole("alert")).toHaveTextContent(/Could not load work orders/);
    expect(screen.queryByText("Buy milk")).toBeNull();
  });
});

describe("WorkOrdersView actions", () => {
  async function open(order: WorkOrderSummary, full: WorkOrderDetail) {
    list(order);
    vi.spyOn(ipc, "workOrder").mockResolvedValue(full);
    render(<WorkOrdersView />);
    fireEvent.click(await screen.findByText(order.title ?? ""));
    await screen.findByRole("heading", { name: new RegExp(order.title ?? "") });
  }

  it("keeps Execute locked until the approval is approved", async () => {
    await open(waiting, detail(waiting, "pending"));
    expect(screen.getByRole("button", { name: "Hold to execute" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Open approvals" })).toBeInTheDocument();
  });

  it("offers a hold-to-execute button once approved, and a click alone does not run it", async () => {
    const run = vi.spyOn(ipc, "workOrderAction");
    await open(waiting, detail(waiting, "approved"));
    const button = screen.getByRole("button", { name: "Hold to execute" });
    expect(button).toBeEnabled();
    fireEvent.click(button); // an assistive click only opens a confirm step
    expect(run).not.toHaveBeenCalled();
  });

  it("cancels in two steps and says it does not undo a finished action", async () => {
    const run = vi.spyOn(ipc, "workOrderAction").mockResolvedValue(detail({ ...waiting, status: "cancelled" }));
    await open(waiting, detail(waiting, "pending"));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(run).not.toHaveBeenCalled();
    expect(screen.getByText(/does not undo an action that already ran/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Keep it" }));
    expect(screen.getByRole("button", { name: "Cancel" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm cancel" }));
    await waitFor(() => expect(run).toHaveBeenCalledWith("a1", "cancel"));
  });

  it("reconciles a stuck order, and offers no Cancel for it", async () => {
    const run = vi.spyOn(ipc, "workOrderAction").mockResolvedValue(detail({ ...stuck, status: "completed" }));
    await open(stuck, detail(stuck));
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Reconcile" }));
    await waitFor(() => expect(run).toHaveBeenCalledWith("b2", "reconcile"));
  });

  it("shows why a refused action was refused and reloads where the order stands", async () => {
    vi.spyOn(ipc, "workOrderAction").mockRejectedValue("too_recent");
    await open(stuck, detail(stuck));
    const load = vi.mocked(ipc.workOrder);
    const before = load.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Reconcile" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/a handler may still be running/);
    expect(screen.getByRole("heading", { name: /Pay rent/ })).toBeInTheDocument();
    await waitFor(() => expect(load.mock.calls.length).toBeGreaterThan(before));
  });

  it("does not call a real Obsidian note a demo", async () => {
    const note = summary("n1", "completed", "Buy milk");
    const full: WorkOrderDetail = {
      ...detail(note),
      type: "create_note",
      steps: [{ seq: 1, tool: "obsidian.write", verifier: "create_note" }],
      receipt: { id: "r", tool: "obsidian.write", source: "executor", adapter: "obsidian", recorded_at: iso(1) },
    };
    await open(note, full);
    expect(screen.queryByText(/fake adapter/)).toBeNull();
    expect(screen.getByText(/obsidian\.write · executor · obsidian/)).toBeInTheDocument();
  });

  it("explains why a note signal was blocked", async () => {
    const blocked = summary("n2", "blocked", "Buy milk", { reason: "vault_not_configured" });
    list(blocked);
    render(<WorkOrdersView />);
    expect(await screen.findByText(/no Obsidian vault is set up/)).toBeInTheDocument();
  });

  it("labels the fake adapter as a demo", async () => {
    await open(waiting, detail(waiting, "pending"));
    expect(screen.getByText(/fake adapter \(demo\)/)).toBeInTheDocument();
  });

  it("shows a missing order's reason when the detail cannot load", async () => {
    list(waiting);
    vi.spyOn(ipc, "workOrder").mockRejectedValue("unknown_work_order");
    render(<WorkOrdersView />);
    fireEvent.click(await screen.findByText("Buy milk"));
    expect(await screen.findByText(/that work order no longer exists/)).toBeInTheDocument();
  });
});

describe("polling", () => {
  it("asks again every few seconds while the window is visible", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const spy = vi.spyOn(ipc, "workOrders").mockResolvedValue([]);
      render(<WorkOrdersView />);
      await waitFor(() => expect(spy).toHaveBeenCalledTimes(1));
      await act(async () => void vi.advanceTimersByTime(5_100));
      expect(spy.mock.calls.length).toBeGreaterThanOrEqual(2);
    } finally {
      vi.useRealTimers();
    }
  });
});
