import { describe, expect, it } from "vitest";
import { isWorkOrderDetail, isWorkOrderList } from "./guards";
import type { WorkOrderDetail, WorkOrderStatus, WorkOrderSummary } from "./types";
import { WORK_ORDER_STATUSES } from "./types";
import { ago, canCancel, canExecute, canReconcile, isStale, matchesFilter, needsActionCount } from "./workorders";

const NOW = Date.parse("2026-01-01T12:00:00Z");
const summary = (status: WorkOrderStatus, extra: Partial<WorkOrderSummary> = {}): WorkOrderSummary => ({
  id: "3f2a9c1e-0000-4000-8000-123456789abc", type: "create_task", status, reason: null, title: "Buy milk",
  approval_request_id: null, created_at: "2026-01-01T11:00:00Z", updated_at: "2026-01-01T11:59:00Z", ...extra,
});
const detail = (status: WorkOrderStatus, approval: string | null = null): WorkOrderDetail => ({
  ...summary(status),
  approval: approval === null ? null : { request_id: "r", status: approval, expires_at: "2026-01-01T13:00:00Z" },
  steps: [], history: [], receipt: null, verification: null,
});

describe("button rules match the web app", () => {
  it("execute needs an approved approval on an order that is awaiting it", () => {
    expect(canExecute(detail("awaiting_approval", "approved"))).toBe(true);
    expect(canExecute(detail("awaiting_approval", "pending"))).toBe(false);
    expect(canExecute(detail("awaiting_approval", null))).toBe(false);
    expect(canExecute(detail("ready", "approved"))).toBe(false);
  });
  it("cancel and reconcile are offered only in their statuses", () => {
    const cancel = WORK_ORDER_STATUSES.filter(canCancel);
    expect(cancel).toEqual(["captured", "planned", "awaiting_approval", "ready", "blocked"]);
    const reconcile = WORK_ORDER_STATUSES.filter(canReconcile);
    expect(reconcile).toEqual(["ready", "running", "verifying", "needs_reconciliation"]);
  });
});

describe("filters and badges", () => {
  it("needs action covers waiting and in-flight orders; finished is the rest", () => {
    for (const s of WORK_ORDER_STATUSES) {
      expect(matchesFilter(s, "all")).toBe(true);
      expect(matchesFilter(s, "needs_action")).not.toBe(matchesFilter(s, "finished"));
    }
    expect(matchesFilter("awaiting_approval", "needs_action")).toBe(true);
    expect(matchesFilter("completed", "needs_action")).toBe(false);
  });
  it("counts the orders that need action", () => {
    expect(needsActionCount([summary("awaiting_approval"), summary("completed"), summary("needs_reconciliation")])).toBe(2);
  });
  it("only an in-flight order can be stale", () => {
    const old = "2026-01-01T11:00:00Z";
    expect(isStale("running", old, NOW)).toBe(true);
    expect(isStale("running", "2026-01-01T11:59:30Z", NOW)).toBe(false);
    expect(isStale("awaiting_approval", old, NOW)).toBe(false);
    expect(isStale("completed", old, NOW)).toBe(false);
    expect(isStale("running", "not a date", NOW)).toBe(false);
  });
  it("writes ages in plain words", () => {
    expect(ago("2026-01-01T11:58:00Z", NOW)).toBe("2 min ago");
    expect(ago("2026-01-01T10:00:00Z", NOW)).toBe("2 h ago");
    expect(ago("2025-12-31T11:00:00Z", NOW)).toBe("yesterday");
    expect(ago("nope", NOW)).toBe("unknown time");
  });
});

describe("guards", () => {
  it("accept the API's shapes and refuse unknown statuses or missing fields", () => {
    expect(isWorkOrderList([summary("completed")])).toBe(true);
    expect(isWorkOrderList([{ ...summary("completed"), status: "exploded" }])).toBe(false);
    expect(isWorkOrderDetail(detail("awaiting_approval", "pending"))).toBe(true);
    expect(isWorkOrderDetail({ ...detail("completed"), history: [{ seq: "x" }] })).toBe(false);
    expect(isWorkOrderDetail({ ...detail("completed"), receipt: { id: 1 } })).toBe(false);
    expect(isWorkOrderDetail(summary("completed"))).toBe(false);
  });
});
