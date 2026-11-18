import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../lib/api";
import {
  FAST_POLL_MS,
  MICROSOFT_SIGN_IN_PREFIX,
  SLOW_POLL_MS,
  cooldownFor,
  isMicrosoftSignInUrl,
  syncLines,
} from "../lib/integrations";
import type { CalendarAccount, CalendarAccounts, OutlookStatus, SignInAttempt, SyncReport } from "../lib/types";
import { Integrations } from "./Integrations";

vi.mock("../state/auth", () => {
  const auth = { state: "in", signIn: vi.fn(), signOut: vi.fn(), expire: vi.fn() };
  return { useAuth: () => auth };
});

const ID1 = "a1000000-0000-4000-8000-000000000001";
const ID2 = "a2000000-0000-4000-8000-000000000002";
const HOSTILE = '<img src=x onerror="window.__pwned=1"> Work';
const MS_URL = `${MICROSOFT_SIGN_IN_PREFIX}common/oauth2/v2.0/authorize?client_id=x&state=abc`;

const account = (over: Partial<CalendarAccount> = {}): CalendarAccount => ({
  id: ID1, provider: "outlook", label: "Work", tenant_kind: "work", status: "connected", demo: false,
  last_sync: null, last_ok_sync: null, ...over,
});
const accountsOf = (accounts: CalendarAccount[], demo = false): CalendarAccounts => ({ accounts, demo_accounts_enabled: demo });
const status = (over: Partial<OutlookStatus> = {}): OutlookStatus => ({
  state: "configured", configured: true, steps: [], listener: { running: true, reason: "listening" },
  cache_persisted: true, accounts: [], attempts: [], ...over,
});
const attempt = (over: Partial<SignInAttempt> = {}): SignInAttempt => ({
  attempt_id: "b1000000-0000-4000-8000-000000000001", label: "Home", kind: "work", status: "pending",
  account_id: null, started_at: "2026-11-17T09:00:00Z", ...over,
});
const ok = (over: Partial<SyncReport> = {}): SyncReport => ({
  outcome: "ok", reason: null, fetched: 3, calendars: 1, retry_after_seconds: null, replayed: false, ...over,
});

function serve(accounts: CalendarAccounts, st: OutlookStatus = status()) {
  vi.spyOn(api, "outlookStatus").mockResolvedValue(st);
  vi.spyOn(api, "calendarAccounts").mockResolvedValue(accounts);
}

const show = () =>
  render(
    <MemoryRouter>
      <Integrations />
    </MemoryRouter>,
  );

beforeEach(() => vi.stubGlobal("open", vi.fn()));
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("the address check", () => {
  it.each([
    [MS_URL, true],
    [`${MICROSOFT_SIGN_IN_PREFIX}consumers/oauth2/v2.0/authorize`, true],
    ["http://login.microsoftonline.com/common/oauth2", false],
    ["https://login.microsoftonline.com.evil.example/common", false],
    ["https://login.microsoftonline.com@evil.example/common", false],
    ["https://evil.example/https://login.microsoftonline.com/", false],
    ["https://login.microsoftonline.com", false],
    ["javascript:alert(1)", false],
    ["//login.microsoftonline.com/common", false],
    ["", false],
  ])("%s -> %s", (url, want) => expect(isMicrosoftSignInUrl(url)).toBe(want));
});

describe("helpers", () => {
  it("says Never synced, and shows a failed sync beside the last good one", () => {
    expect(syncLines({ last_sync: null, last_ok_sync: null })).toEqual(["Never synced"]);
    const good = { outcome: "ok", fetched: 1, started_at: "2026-01-01T00:00:00Z", finished_at: "2026-01-01T00:00:01Z", retry_after_seconds: null };
    expect(syncLines({ last_sync: { ...good, outcome: "error" }, last_ok_sync: good })).toHaveLength(2);
    // The API sends two separate objects for the same sync (JSON has no shared references).
    expect(syncLines({ last_sync: good, last_ok_sync: { ...good } })).toHaveLength(1);
  });

  it("pauses only for a rate limit and never beyond an hour", () => {
    expect(cooldownFor(ok())).toBe(0);
    expect(cooldownFor(ok({ outcome: "rate_limited", retry_after_seconds: 30 }))).toBe(30);
    expect(cooldownFor(ok({ outcome: "rate_limited", retry_after_seconds: 999_999 }))).toBe(3600);
  });
});

describe("Integrations page", () => {
  it("shows setup steps and no sign-in form while Outlook is not set up", async () => {
    serve(accountsOf([]), status({ state: "disconnected", configured: false, steps: ["Register an app.", "Copy the id."] }));
    show();
    const setup = await screen.findByRole("region", { name: "Outlook setup" });
    expect(within(setup).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Register an app.", "Copy the id."]);
    expect(screen.queryByRole("button", { name: "Sign in with Microsoft" })).toBeNull();
    expect(screen.getByText(/Set up Outlook sign-in first/)).toBeInTheDocument();
  });

  it("lists two demo accounts as separate rows, each with a Demo badge", async () => {
    serve(accountsOf([
      account({ label: "Sandbox A", demo: true, provider: "fake", tenant_kind: "unknown" }),
      account({ id: ID2, label: "Sandbox B", demo: true, provider: "fake", tenant_kind: "unknown" }),
      account({ id: "a3000000-0000-4000-8000-000000000003", label: "Real" }),
    ]));
    show();
    for (const name of ["Sandbox A", "Sandbox B"]) {
      expect(within(await screen.findByRole("listitem", { name: `Account ${name}` })).getByText("Demo")).toBeInTheDocument();
    }
    expect(within(screen.getByRole("listitem", { name: "Account Real" })).queryByText("Demo")).toBeNull();
  });

  it("renders a hostile label as text: no element, no script", async () => {
    serve(accountsOf([account({ label: HOSTILE })]));
    show();
    await screen.findByText(HOSTILE);
    expect(document.querySelector("img")).toBeNull();
    expect((window as unknown as { __pwned?: number }).__pwned).toBeUndefined();
  });

  describe("adding an account", () => {
    async function fillAndSubmit() {
      serve(accountsOf([]));
      show();
      fireEvent.change(await screen.findByLabelText("Account name"), { target: { value: "  Home  " } });
      fireEvent.click(screen.getByRole("button", { name: "Sign in with Microsoft" }));
    }

    it("opens Microsoft's address in a new tab without an opener, and offers it to copy", async () => {
      const start = vi.spyOn(api, "startSignIn").mockResolvedValue({ authorization_url: MS_URL, attempt_id: "x", expires_in_seconds: 600 });
      const writeText = vi.fn().mockResolvedValue(undefined);
      Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
      await fillAndSubmit();
      await waitFor(() => expect(window.open).toHaveBeenCalledWith(MS_URL, "_blank", "noopener"));
      expect(start).toHaveBeenCalledWith("Home", "work"); // trimmed
      expect(await screen.findByText(MS_URL)).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Copy" }));
      await waitFor(() => expect(writeText).toHaveBeenCalledWith(MS_URL));
    });

    it("refuses an address on any other host: nothing is opened and nothing is shown", async () => {
      vi.spyOn(api, "startSignIn").mockResolvedValue({ authorization_url: "https://evil.example/login", attempt_id: "x", expires_in_seconds: 600 });
      await fillAndSubmit();
      expect(await screen.findByRole("alert")).toHaveTextContent(/could not be started/);
      expect(window.open).not.toHaveBeenCalled();
      expect(screen.queryByText(/evil\.example/)).toBeNull();
    });

    it.each([
      ["outlook_not_configured", /not set up/],
      ["sign_in_unavailable", /not available/],
      ["sign_in_start_failed", /could not be started/],
    ])("explains %s in words and opens nothing", async (detail, words) => {
      vi.spyOn(api, "startSignIn").mockRejectedValue(new ApiError(503, detail));
      await fillAndSubmit();
      expect(await screen.findByRole("alert")).toHaveTextContent(words);
      expect(window.open).not.toHaveBeenCalled();
    });

    it("needs a name before it can be pressed", async () => {
      serve(accountsOf([]));
      show();
      expect(await screen.findByRole("button", { name: "Sign in with Microsoft" })).toBeDisabled();
    });
  });

  describe("polling", () => {
    it("asks fast while a sign-in is pending, slowly otherwise, and refreshes accounts when it ends", async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      const statusCall = vi.spyOn(api, "outlookStatus").mockResolvedValue(status({ attempts: [attempt()] }));
      const accountsCall = vi.spyOn(api, "calendarAccounts").mockResolvedValue(accountsOf([]));
      show();
      expect(await screen.findByText(/waiting for you to finish in the browser/)).toBeInTheDocument();
      const before = statusCall.mock.calls.length;
      await act(async () => void vi.advanceTimersByTime(FAST_POLL_MS * 2 + 100));
      expect(statusCall.mock.calls.length).toBeGreaterThanOrEqual(before + 2); // every 3 s
      const accountReads = accountsCall.mock.calls.length;
      statusCall.mockResolvedValue(status({ attempts: [attempt({ status: "connected", account_id: ID1 })] }));
      accountsCall.mockResolvedValue(accountsOf([account({ label: "Home" })]));
      await act(async () => void vi.advanceTimersByTime(FAST_POLL_MS + 100));
      expect(await screen.findByRole("listitem", { name: "Account Home" })).toBeInTheDocument();
      expect(accountsCall.mock.calls.length).toBeGreaterThan(accountReads); // refreshed on the final state
      const settled = statusCall.mock.calls.length;
      await act(async () => void vi.advanceTimersByTime(FAST_POLL_MS * 3));
      expect(statusCall.mock.calls.length).toBe(settled); // slow again: nothing in 9 s
      await act(async () => void vi.advanceTimersByTime(SLOW_POLL_MS));
      expect(statusCall.mock.calls.length).toBeGreaterThan(settled);
    });

    it.each([
      ["consent_required", /needs consent/],
      ["abandoned", /not finished/],
      ["failed", /failed/],
    ])("says what a %s sign-in meant", async (state, words) => {
      serve(accountsOf([]), status({ attempts: [attempt({ status: state as SignInAttempt["status"] })] }));
      show();
      const list = await screen.findByRole("list", { name: "Recent sign-ins" });
      expect(within(list).getByText(words)).toBeInTheDocument();
    });
  });

  describe("sync", () => {
    it("sends a different idempotency key for every press and reports the outcome", async () => {
      serve(accountsOf([account()]));
      const sync = vi.spyOn(api, "syncAccount").mockResolvedValue(ok());
      show();
      const row = await screen.findByRole("listitem", { name: "Account Work" });
      fireEvent.click(within(row).getByRole("button", { name: "Sync now" }));
      expect(await within(row).findByText("Synced 3 events.")).toBeInTheDocument();
      fireEvent.click(within(row).getByRole("button", { name: "Sync now" }));
      await waitFor(() => expect(sync).toHaveBeenCalledTimes(2));
      expect(sync.mock.calls[0]?.[1]).toBeTruthy();
      expect(sync.mock.calls[0]?.[1]).not.toBe(sync.mock.calls[1]?.[1]);
      expect(sync.mock.calls[0]?.[0]).toBe(ID1);
    });

    it("cannot be pressed twice while it runs", async () => {
      serve(accountsOf([account()]));
      let finish: (r: SyncReport) => void = () => undefined;
      const sync = vi.spyOn(api, "syncAccount").mockReturnValue(new Promise((r) => (finish = r)));
      show();
      const row = await screen.findByRole("listitem", { name: "Account Work" });
      fireEvent.click(within(row).getByRole("button", { name: "Sync now" }));
      const busy = await within(row).findByRole("button", { name: "Syncing…" });
      expect(busy).toBeDisabled();
      fireEvent.click(busy);
      expect(sync).toHaveBeenCalledTimes(1);
      await act(async () => finish(ok()));
    });

    it.each([
      [409, "sync_in_progress", /already running/],
      [404, "unknown_account", /no longer exists/],
      [503, "provider_unavailable", /not available/],
      [503, "sync_inconclusive", /could not be confirmed/],
      [409, "idempotency_key_conflict", /already used/],
    ])("explains %s %s in words", async (statusCode, detail, words) => {
      serve(accountsOf([account()]));
      vi.spyOn(api, "syncAccount").mockRejectedValue(new ApiError(statusCode, detail));
      show();
      const row = await screen.findByRole("listitem", { name: "Account Work" });
      fireEvent.click(within(row).getByRole("button", { name: "Sync now" }));
      expect(await within(row).findByText(words)).toBeInTheDocument();
    });

    it("holds the button off after the API's own rate limit", async () => {
      serve(accountsOf([account()]));
      vi.spyOn(api, "syncAccount").mockRejectedValue(new ApiError(429, "rate limit exceeded"));
      show();
      const row = await screen.findByRole("listitem", { name: "Account Work" });
      fireEvent.click(within(row).getByRole("button", { name: "Sync now" }));
      expect(await within(row).findByRole("button", { name: "Wait to sync again" })).toBeDisabled();
    });

    it("holds the button off for a provider's rate limit and then lets it back", async () => {
      serve(accountsOf([account()]));
      vi.spyOn(api, "syncAccount").mockResolvedValue(ok({ outcome: "rate_limited", retry_after_seconds: 1 }));
      show();
      const row = await screen.findByRole("listitem", { name: "Account Work" });
      fireEvent.click(within(row).getByRole("button", { name: "Sync now" }));
      expect(await within(row).findByRole("button", { name: "Wait to sync again" })).toBeDisabled();
      expect(await within(row).findByRole("button", { name: "Sync now" }, { timeout: 3000 })).toBeEnabled();
    });
  });

  describe("remove", () => {
    it("asks first and removes nothing until confirmed", async () => {
      serve(accountsOf([account()]));
      const remove = vi.spyOn(api, "removeAccount").mockResolvedValue({ account_id: ID1, status: "removed" });
      show();
      const row = await screen.findByRole("listitem", { name: "Account Work" });
      fireEvent.click(within(row).getByRole("button", { name: "Remove" }));
      fireEvent.click(within(row).getByRole("button", { name: "Keep" }));
      expect(remove).not.toHaveBeenCalled();
      fireEvent.click(within(row).getByRole("button", { name: "Remove" }));
      fireEvent.click(within(row).getByRole("button", { name: "Yes, remove" }));
      await waitFor(() => expect(remove).toHaveBeenCalledWith(ID1));
    });

    it("says why when sign-out fails and keeps the account", async () => {
      serve(accountsOf([account()]));
      vi.spyOn(api, "removeAccount").mockRejectedValue(new ApiError(503, "sign_out_failed"));
      show();
      const row = await screen.findByRole("listitem", { name: "Account Work" });
      fireEvent.click(within(row).getByRole("button", { name: "Remove" }));
      fireEvent.click(within(row).getByRole("button", { name: "Yes, remove" }));
      expect(await within(row).findByText(/account was not removed/)).toBeInTheDocument();
      expect(screen.getByRole("listitem", { name: "Account Work" })).toBeInTheDocument();
    });
  });

  describe("calendars", () => {
    const CAL = "c1000000-0000-4000-8000-000000000001";
    const list = (synced: boolean) => ({
      synced,
      calendars: synced ? [{ id: CAL, name: "Team <b>plan</b>", enabled: true, demo: false }] : [],
    });

    it("shows switches with aria-checked and changes them through the API, names as text", async () => {
      serve(accountsOf([account()]));
      vi.spyOn(api, "calendarList").mockResolvedValue(list(true));
      const toggle = vi.spyOn(api, "setCalendarEnabled").mockResolvedValue({ id: CAL, enabled: false });
      show();
      const row = await screen.findByRole("listitem", { name: "Account Work" });
      fireEvent.click(within(row).getByRole("button", { name: "Calendars" }));
      const sw = await within(row).findByRole("switch", { name: /Team <b>plan<\/b>/ });
      expect(sw).toHaveAttribute("aria-checked", "true");
      expect(row.querySelector("b")).toBeNull();
      fireEvent.click(sw);
      await waitFor(() => expect(sw).toHaveAttribute("aria-checked", "false"));
      expect(toggle).toHaveBeenCalledWith(ID1, CAL, false);
    });

    it("says calendars appear after the first sync", async () => {
      serve(accountsOf([account()]));
      vi.spyOn(api, "calendarList").mockResolvedValue(list(false));
      show();
      const row = await screen.findByRole("listitem", { name: "Account Work" });
      fireEvent.click(within(row).getByRole("button", { name: "Calendars" }));
      expect(await within(row).findByText("Calendars appear after the first sync.")).toBeInTheDocument();
    });
  });

  describe("demo accounts", () => {
    it("shows the button only when the API says they are on", async () => {
      serve(accountsOf([], false));
      const { unmount } = show();
      await screen.findByText("No calendar accounts yet.");
      expect(screen.queryByRole("button", { name: "Add demo account" })).toBeNull();
      unmount();
      serve(accountsOf([], true));
      show();
      expect(await screen.findByRole("button", { name: "Add demo account" })).toBeInTheDocument();
    });

    it("sends a fresh key each time and says why when refused", async () => {
      serve(accountsOf([], true));
      const add = vi.spyOn(api, "createDemoAccount").mockResolvedValue({});
      show();
      const button = await screen.findByRole("button", { name: "Add demo account" });
      fireEvent.click(button);
      fireEvent.click(button);
      await waitFor(() => expect(add).toHaveBeenCalledTimes(2));
      expect(add.mock.calls[0]?.[1]).not.toBe(add.mock.calls[1]?.[1]);
      add.mockRejectedValue(new ApiError(403, "demo_accounts_disabled"));
      fireEvent.click(button);
      expect(await screen.findByRole("alert")).toHaveTextContent(/switched off/);
    });
  });

  describe("loading, errors and stale data", () => {
    it("says why nothing loaded", async () => {
      vi.spyOn(api, "outlookStatus").mockRejectedValue(new ApiError(0, "unreachable"));
      vi.spyOn(api, "calendarAccounts").mockRejectedValue(new ApiError(0, "unreachable"));
      show();
      expect(await screen.findByRole("alert")).toHaveTextContent(/not reachable/);
    });

    it("keeps earlier accounts on screen and marks them stale when a refresh fails", async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      serve(accountsOf([account()]));
      show();
      await screen.findByRole("listitem", { name: "Account Work" });
      vi.mocked(api.calendarAccounts).mockRejectedValue(new ApiError(0, "unreachable"));
      await act(async () => void vi.advanceTimersByTime(SLOW_POLL_MS + 100));
      expect(await screen.findByText(/Stale: the last refresh failed/)).toBeInTheDocument();
      expect(screen.getByRole("listitem", { name: "Account Work" })).toBeInTheDocument();
    });
  });
});
