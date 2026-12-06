import type { CalendarConnection, CalendarProvider, ConnectionStatus, SignInAttempt } from "./types";

/**
 * The provider consoles the setup guide names. They are shown as text to copy and are never rendered
 * as links or opened by the app, so the GUI still opens only Microsoft's and Google's sign-in hosts
 * (ADR 0008). Fixed here, never taken from the API.
 */
export const SETUP_ADDRESSES = {
  entra: "https://entra.microsoft.com/",
  googleCalendarApi: "https://console.cloud.google.com/apis/library/calendar-json.googleapis.com",
  googleCredentials: "https://console.cloud.google.com/apis/credentials",
} as const;

/** Microsoft's sign-in host: one of the two addresses this app ever opens in a new tab. */
export const MICROSOFT_SIGN_IN_PREFIX = "https://login.microsoftonline.com/";

/** True only for an https address on Microsoft's sign-in host with no credentials in it. */
export function isMicrosoftSignInUrl(url: string): boolean {
  if (!url.startsWith(MICROSOFT_SIGN_IN_PREFIX)) return false;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" && parsed.hostname === "login.microsoftonline.com" &&
      parsed.username === "" && parsed.password === "";
  } catch {
    return false;
  }
}

/** Canonical address of Google's OAuth consent page, with no embedded credentials. */
function googleSignInHref(url: string): string | null {
  try {
    const parsed = new URL(url);
    return parsed.origin === "https://accounts.google.com" && parsed.pathname === "/o/oauth2/v2/auth" &&
      parsed.username === "" && parsed.password === "" ? parsed.href : null;
  } catch {
    return null;
  }
}

export function isGoogleSignInUrl(url: string): boolean {
  return googleSignInHref(url) !== null;
}

/** The provider's sign-in address, or null when it is not on that provider's own host. */
export function checkedSignInUrl(provider: CalendarProvider, url: string): string | null {
  if (provider === "outlook") return isMicrosoftSignInUrl(url) ? url : null;
  if (provider === "google") return googleSignInHref(url);
  return null;
}

/** Only an https link is ever rendered as a link (meeting and source links come from providers). */
export function safeHref(link: string | null | undefined): string | null {
  if (!link) return null;
  try {
    return new URL(link).protocol === "https:" ? link : null;
  } catch {
    return null;
  }
}

export const FAST_POLL_MS = 3000;
export const SLOW_POLL_MS = 15000;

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

export function statusTone(status: ConnectionStatus): "ok" | "warn" | "bad" | "neutral" {
  switch (status) {
    case "connected":
      return "ok";
    case "rate_limited":
    case "unavailable":
      return "warn";
    case "reconnect_required":
    case "consent_required":
      return "bad";
    default:
      return "neutral";
  }
}

export function statusHint(status: ConnectionStatus): string | null {
  switch (status) {
    case "reconnect_required":
      return "The sign-in expired or was revoked. Reconnect to see new events; the last loaded ones stay.";
    case "consent_required":
      return "This account has not granted calendar read permission (an admin may need to approve the app). Reconnect after it is granted.";
    case "rate_limited":
      return "The provider asked SIVART to slow down. It will try again later.";
    case "unavailable":
      return "The provider did not answer. Other accounts are unaffected; it will try again.";
    default:
      return null;
  }
}

/** Who the connection is, in one line: provider and confirmed email when there is one. */
export function whoText(connection: Pick<CalendarConnection, "provider" | "email">): string {
  const name = PROVIDER_NAME[connection.provider];
  return connection.email ? `${name} · ${connection.email}` : name;
}

export function loadedText(connection: CalendarConnection): string {
  const ok = connection.last_ok_fetch;
  return ok ? `Last loaded ${new Date(ok.finished_at).toLocaleString()}` : "Not loaded yet";
}

export function attemptText(status: SignInAttempt["status"]): string {
  switch (status) {
    case "pending":
      return "waiting for you to finish signing in";
    case "connected":
      return "connected";
    case "consent_required":
      return "permission is needed (an admin may need to approve, or a calendar box was unticked)";
    case "abandoned":
      return "sign-in was cancelled or not finished";
    default:
      return "sign-in failed";
  }
}
