import type { AccountStatus, CalendarAccount, SyncReport, SyncSummary } from "./types";

/** Microsoft's sign-in host: the only address this page ever opens in a new tab. */
export const MICROSOFT_SIGN_IN_PREFIX = "https://login.microsoftonline.com/";

/** True only for an https address on Microsoft's sign-in host. Anything else is never opened. */
export function isMicrosoftSignInUrl(url: string): boolean {
  if (!url.startsWith(MICROSOFT_SIGN_IN_PREFIX)) return false;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" && parsed.hostname === "login.microsoftonline.com" && parsed.username === "";
  } catch {
    return false;
  }
}

/** How often the page asks while a sign-in is waiting in the browser, and otherwise. */
export const FAST_POLL_MS = 3000;
export const SLOW_POLL_MS = 15000;
/** Sync now stays off this long after the API's own rate limit answers. */
export const API_RATE_LIMIT_SECONDS = 60;
const MAX_COOLDOWN_SECONDS = 3600;

export const STATUS_TEXT: Record<AccountStatus, string> = {
  disconnected: "Disconnected",
  connected: "Connected",
  syncing: "Syncing",
  stale: "Stale",
  rate_limited: "Rate limited",
  expired: "Sign-in expired",
  consent_required: "Needs admin consent",
  error: "Error",
};

export function statusTone(status: AccountStatus): "ok" | "warn" | "bad" | "neutral" {
  switch (status) {
    case "connected":
    case "syncing":
      return "ok";
    case "stale":
    case "rate_limited":
      return "warn";
    case "expired":
    case "consent_required":
    case "error":
      return "bad";
    default:
      return "neutral";
  }
}

/** What an account needs from the owner, in a sentence; null when nothing is wrong. */
export function statusHint(status: AccountStatus): string | null {
  switch (status) {
    case "expired":
      return "Sign in again to reconnect this account: add it again below with the same Microsoft account.";
    case "consent_required":
      return "Microsoft needs consent for this app before it can read this calendar.";
    case "rate_limited":
      return "Microsoft asked SIVART to slow down; try again later.";
    case "stale":
      return "The last sync is old. Sync now to refresh.";
    case "error":
      return "The last sync failed.";
    default:
      return null;
  }
}

function when(iso: string): string {
  const t = Date.parse(iso);
  return Number.isNaN(t) ? iso : new Date(t).toLocaleString();
}

const summary = (s: SyncSummary): string => `${when(s.finished_at)}, ${s.fetched} ${s.fetched === 1 ? "event" : "events"}`;

/** Last sync and last good sync in words; "Never synced" when there is none. */
export function syncLines(account: Pick<CalendarAccount, "last_sync" | "last_ok_sync">): string[] {
  const { last_sync: last, last_ok_sync: ok } = account;
  if (last === null && ok === null) return ["Never synced"];
  const lines: string[] = [];
  if (last !== null) lines.push(`Last sync: ${last.outcome}, ${summary(last)}`);
  // Equal by value, not identity: the API sends two separate objects even when they are the same sync.
  if (ok !== null && !(last !== null && ok.started_at === last.started_at && ok.outcome === last.outcome)) {
    lines.push(`Last good sync: ${summary(ok)}`);
  }
  return lines;
}

export function reportText(report: SyncReport): string {
  switch (report.outcome) {
    case "ok":
      return `Synced ${report.fetched} ${report.fetched === 1 ? "event" : "events"}.`;
    case "rate_limited":
      return "Microsoft asked SIVART to slow down.";
    case "expired":
      return "Sign-in expired. Add the account again to reconnect it.";
    case "consent_required":
      return "Microsoft needs consent for this app.";
    case "inconclusive":
      return "The sync could not be confirmed.";
    case "refused":
      return `The sync was refused${report.reason === null ? "" : ` (${report.reason})`}.`;
    default:
      return "The sync failed.";
  }
}

/** Seconds Sync now should stay off after a report, or 0. A provider's wait is capped. */
export function cooldownFor(report: SyncReport): number {
  if (report.outcome !== "rate_limited") return 0;
  const wait = report.retry_after_seconds ?? API_RATE_LIMIT_SECONDS;
  return Math.min(Math.max(wait, 1), MAX_COOLDOWN_SECONDS);
}

/** What a finished sign-in attempt means, in words. */
export function attemptText(status: string): string {
  switch (status) {
    case "pending":
      return "waiting for you to finish in the browser";
    case "connected":
      return "connected";
    case "consent_required":
      return "Microsoft needs consent for this app";
    case "abandoned":
      return "not finished";
    default:
      return "failed";
  }
}
