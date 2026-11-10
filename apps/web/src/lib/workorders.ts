import type { WorkOrderStatus } from "./types";

export const STATUSES: readonly WorkOrderStatus[] = [
  "captured",
  "planned",
  "awaiting_approval",
  "ready",
  "running",
  "verifying",
  "completed",
  "blocked",
  "denied",
  "cancelled",
  "failed",
  "needs_reconciliation",
];

export const DEMO_NOTICE = "Demo adapter: no real task system is touched.";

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

export function statusTone(status: WorkOrderStatus): Tone {
  return TONES[status];
}

/** The status is always spelled out; colour only reinforces it. */
export function statusLabel(status: WorkOrderStatus): string {
  return status === "needs_reconciliation" ? "needs reconciliation" : status.replaceAll("_", " ");
}

/** Statuses a person is not waiting on: if they stop changing, something is stuck. */
const ACTIVE = new Set<WorkOrderStatus>(["captured", "planned", "ready", "running", "verifying"]);
/** The API refuses reconcile (too_recent) until 10 minutes after the last change. */
export const RECONCILE_LEASE_MS = 600_000;
export const STALE_AFTER_MS = 120_000;

export function isStale(status: WorkOrderStatus, updatedAt: string, now: number): boolean {
  const at = new Date(updatedAt).getTime();
  return ACTIVE.has(status) && !Number.isNaN(at) && now - at > STALE_AFTER_MS;
}

export function canExecute(order: {
  status: WorkOrderStatus;
  approval: { status: string } | null;
}): boolean {
  return order.status === "awaiting_approval" && order.approval?.status === "approved";
}

export function canReconcile(status: WorkOrderStatus): boolean {
  return ["needs_reconciliation", "running", "ready", "verifying"].includes(status);
}

export function canCancel(status: WorkOrderStatus): boolean {
  return ["captured", "planned", "awaiting_approval", "ready"].includes(status);
}

/** Display text for a history detail value; always rendered as a text node. */
export function detailText(detail: Record<string, string | number | boolean | null>): string {
  return Object.entries(detail)
    .map(([key, value]) => `${key}=${String(value)}`)
    .join(", ");
}
