import type { CalendarAccount, CalendarProvider, ConnectionStatus, MonthRefresh } from "./types";

/** How often the open Integrations screen asks the API (two reads per round). */
export const REFRESH_MS = 10_000;
/** How long Refresh stays off after the API's own rate limit answers (Rust does not pass headers). */
export const API_RATE_LIMIT_SECONDS = 60;
/** The longest a cooldown is shown, whatever a provider asks for. */
const MAX_COOLDOWN_SECONDS = 3600;

export const PROVIDER_NAME: Record<CalendarProvider, string> = {
  outlook: "Outlook",
  google: "Google",
  icloud: "iCloud",
  demo: "Sample data",
};

export const STATUS_TEXT: Record<ConnectionStatus, string> = {
  connected: "Connected",
  reconnect_required: "Sign-in expired",
  consent_required: "Permission needed",
  rate_limited: "Rate limited",
  unavailable: "Provider unavailable",
  disconnected: "Disconnected",
};

/** What an account needs from the owner, in a sentence; null when nothing is wrong. */
export function statusHint(status: ConnectionStatus): string | null {
  switch (status) {
    case "reconnect_required":
      return "The sign-in expired. Reconnect it from the web app; other accounts keep working.";
    case "consent_required":
      return "This account has not granted calendar read permission. Reconnect from the web app once it is granted.";
    case "rate_limited":
      return "The provider asked SIVART to slow down; it will try again later.";
    case "unavailable":
      return "The provider did not answer; it will try again.";
    default:
      return null;
  }
}

/** Provider and confirmed email in one line. */
export function whoText(account: Pick<CalendarAccount, "provider" | "email">): string {
  const name = PROVIDER_NAME[account.provider];
  return account.email === null ? name : `${name} · ${account.email}`;
}

function when(iso: string): string {
  const t = Date.parse(iso);
  return Number.isNaN(t) ? iso : new Date(t).toLocaleString();
}

/** When the account last loaded a month fully: "Not loaded yet" when never. */
export function loadedLine(account: Pick<CalendarAccount, "last_ok_fetch">): string {
  const ok = account.last_ok_fetch;
  return ok === null ? "Not loaded yet" : `Last loaded ${when(ok.finished_at)} (${ok.month})`;
}

/** The outcome of refreshing one account's month, as one sentence. */
export function refreshText(report: MonthRefresh): string {
  const mine = report.connections[0];
  if (mine === undefined) return "Nothing was refreshed.";
  switch (mine.state) {
    case "fetched":
    case "cached":
      return `Refreshed ${report.month}.`;
    case "pending":
      return "Still loading on the server; check back in a moment.";
    case "needs_sign_in":
      return "Sign-in is needed. Reconnect this account from the web app.";
    default:
      return mine.outcome === "rate_limited" ? "The provider asked SIVART to slow down." : "The refresh failed.";
  }
}

/** Seconds Refresh should stay off after a report, or 0. A provider's wait is capped. */
export function cooldownFor(report: MonthRefresh): number {
  const mine = report.connections[0];
  if (mine?.outcome !== "rate_limited") return 0;
  const wait = mine.retry_after_seconds ?? API_RATE_LIMIT_SECONDS;
  return Math.min(Math.max(wait, 1), MAX_COOLDOWN_SECONDS);
}

/** This month as "YYYY-MM", in local time. */
export function thisMonth(now: Date = new Date()): string {
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
}

/** Where the web app's Integrations page lives, as text to copy. Never made into a link here. */
export const webAddress = (base: string): string => `${base.replace(/\/+$/, "")}/#/integrations`;
