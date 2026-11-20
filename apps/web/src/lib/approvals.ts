import type { ApprovalRequest } from "./types";

/** Whole seconds left until `expiresAt`, never negative; 0 for an unparsable date. */
export function secondsLeft(expiresAt: string, now: number): number {
  const end = new Date(expiresAt).getTime();
  return Number.isNaN(end) ? 0 : Math.max(0, Math.ceil((end - now) / 1000));
}

export function countdownText(seconds: number): string {
  if (seconds <= 0) return "expired";
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  return h > 0 ? `${h}h ${m}m left` : m > 0 ? `${m}m ${s}s left` : `${s}s left`;
}

/** Plain text; objects become JSON. Always rendered as a text node, never as HTML. */
export function valueText(value: unknown): string {
  return typeof value === "string" ? value : (JSON.stringify(value) ?? String(value));
}

export interface ArgLine {
  key: string;
  hidden: boolean;
  text: string;
}

/** Hidden fields are always labelled, even if a redacted placeholder value is present. */
export function argLines(
  request: Pick<ApprovalRequest, "arguments_redacted" | "hidden_fields">,
): ArgLine[] {
  const hidden = new Set(request.hidden_fields);
  const keys = new Set([...Object.keys(request.arguments_redacted), ...hidden]);
  return [...keys].map((key) => ({
    key,
    hidden: hidden.has(key),
    text: key in request.arguments_redacted ? valueText(request.arguments_redacted[key]) : "",
  }));
}

/** Rows for a tab: decisions made in this page stay visible (pending tab) with the status the API returned. */
export function mergeRows(
  server: ApprovalRequest[],
  local: Record<string, ApprovalRequest>,
  tab: "pending" | "decided",
): ApprovalRequest[] {
  const shown = server
    .filter((r) => (tab === "pending" ? r.status === "pending" || r.id in local : r.status !== "pending"))
    .map((r) => local[r.id] ?? r);
  if (tab === "decided") return shown;
  const ids = new Set(shown.map((r) => r.id));
  return [...Object.values(local).filter((r) => !ids.has(r.id)), ...soonestFirst(shown)];
}

/** Soonest expiry first, so the request that lapses next is read first. Unparsable dates sort last. */
export function soonestFirst(rows: ApprovalRequest[]): ApprovalRequest[] {
  const time = (r: ApprovalRequest) => {
    const t = new Date(r.expires_at).getTime();
    return Number.isNaN(t) ? Number.POSITIVE_INFINITY : t;
  };
  return [...rows].sort((a, b) => time(a) - time(b));
}

/** The decided list shows this many rows until the owner asks for the rest. */
export const DECIDED_LIMIT = 20;
