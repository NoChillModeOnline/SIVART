import { useEffect, useState } from "react";
import type { ApprovalRequest } from "./types";

export interface Summary {
  headline: string;
  /** One line per top-level argument: its name, marked when the API could not show it in full. */
  fields: string[];
}

/** A short, readable account of what approving will do, derived from the redacted arguments. */
export function summarize(request: ApprovalRequest): Summary {
  let keys: string[] = [];
  try {
    const parsed: unknown = JSON.parse(request.body);
    if (typeof parsed === "object" && parsed !== null && !Array.isArray(parsed)) keys = Object.keys(parsed);
  } catch {
    // not JSON (a demo shell command, say): no field list
  }
  const hidden = new Set(request.hidden ?? []);
  return {
    headline: request.kind === "tool" ? `Run the tool "${request.title}"` : request.title,
    fields: keys.map((k) => (hidden.has(k) ? `${k} (hidden)` : k)),
  };
}

/** Seconds until `expiresAt`, ticking each second; null when there is no usable expiry. */
export function secondsLeft(expiresAt: string | undefined, now = Date.now()): number | null {
  if (expiresAt === undefined || expiresAt === "") return null;
  const t = Date.parse(expiresAt);
  return Number.isNaN(t) ? null : Math.max(0, Math.floor((t - now) / 1000));
}

export function formatCountdown(seconds: number): string {
  if (seconds <= 0) return "expired";
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return m > 0 ? `${m}m ${String(s).padStart(2, "0")}s` : `${s}s`;
}

export function useCountdown(expiresAt: string | undefined): number | null {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (expiresAt === undefined || expiresAt === "") return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [expiresAt]);
  return secondsLeft(expiresAt, now);
}
