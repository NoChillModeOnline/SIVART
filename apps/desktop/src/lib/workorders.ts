import type { WorkOrderDetail, WorkOrderStatus, WorkOrderSummary } from "./types";

export type Tone = "neutral" | "accent" | "ok" | "warn" | "bad";

const TONES: Record<WorkOrderStatus, Tone> = {
  captured: "neutral",
  planned: "neutral",
  awaiting_approval: "warn",
  ready: "accent",
  running: "accent",
  verifying: "accent",
  completed: "ok",
  blocked: "bad",
  denied: "neutral",
  cancelled: "neutral",
  failed: "bad",
  needs_reconciliation: "bad",
};

export const statusTone = (status: WorkOrderStatus): Tone => TONES[status];

/** The status is always spelled out; colour only reinforces it. */
export const statusLabel = (status: WorkOrderStatus): string => status.replaceAll("_", " ");

/** Orders a person may need to act on or watch. */
const NEEDS_ACTION = new Set<WorkOrderStatus>([
  "awaiting_approval",
  "needs_reconciliation",
  "ready",
  "running",
  "verifying",
]);

/** Statuses that should keep moving; if they stop, something is stuck. */
const ACTIVE = new Set<WorkOrderStatus>(["captured", "planned", "ready", "running", "verifying"]);
export const STALE_AFTER_MS = 120_000;

export type OrderFilter = "all" | "needs_action" | "finished";

export function matchesFilter(status: WorkOrderStatus, filter: OrderFilter): boolean {
  if (filter === "all") return true;
  return NEEDS_ACTION.has(status) === (filter === "needs_action");
}

export const needsActionCount = (orders: readonly WorkOrderSummary[]): number =>
  orders.filter((o) => NEEDS_ACTION.has(o.status)).length;

export function isStale(status: WorkOrderStatus, updatedAt: string, now: number): boolean {
  const at = new Date(updatedAt).getTime();
  return ACTIVE.has(status) && !Number.isNaN(at) && now - at > STALE_AFTER_MS;
}

export const canExecute = (o: Pick<WorkOrderDetail, "status" | "approval">): boolean =>
  o.status === "awaiting_approval" && o.approval?.status === "approved";

export const canReconcile = (status: WorkOrderStatus): boolean =>
  ["needs_reconciliation", "running", "ready", "verifying"].includes(status);

export const canCancel = (status: WorkOrderStatus): boolean =>
  ["captured", "planned", "awaiting_approval", "ready", "blocked"].includes(status);

/** "2 min ago", "1 h ago", "yesterday". Never throws on a bad date. */
export function ago(iso: string, now: number): string {
  const at = new Date(iso).getTime();
  if (Number.isNaN(at)) return "unknown time";
  const mins = Math.max(0, Math.round((now - at) / 60_000));
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins} min ago`;
  const hours = Math.round(mins / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.round(hours / 24);
  return days === 1 ? "yesterday" : `${days} days ago`;
}
