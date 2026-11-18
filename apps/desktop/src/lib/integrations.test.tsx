import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { IntegrationsDialog } from "../components/IntegrationsDialog";
import { IconRail } from "../layouts/IconRail";
import { CommandPalette } from "../layouts/CommandPalette";
import { useIntegrationsStore } from "../store/useIntegrationsStore";
import { resetDemoIntegrations } from "./demo";
import { isCalendarAccounts, isCalendarList, isOutlookStatus, isSyncReport } from "./guards";
import { API_RATE_LIMIT_SECONDS, REFRESH_MS, cooldownFor, reportText, syncLines, webAddress } from "./integrations";
import { ipc } from "./ipc";
import type { CalendarAccount, CalendarAccounts, OutlookStatus, SyncReport } from "./types";

const ID1 = "a1000000-0000-4000-8000-000000000001";
const ID2 = "a2000000-0000-4000-8000-000000000002";
const HOSTILE = '<img src=x onerror="window.__pwned=1"> Work';

const account = (over: Partial<CalendarAccount> = {}): CalendarAccount => ({
  id: ID1, provider: "outlook", label: "Work", tenant_kind: "work", status: "connected", demo: false,
  last_sync: null, last_ok_sync: null, ...over,
});
const accountsOf = (accounts: CalendarAccount[], demo = false): CalendarAccounts => ({ accounts, demo_accounts_enabled: demo });
const status = (over: Partial<OutlookStatus> = {}): OutlookStatus => ({
  state: "configured", configured: true, steps: [], listener: { running: true, reason: "listening" },
  cache_persisted: true, attempts: [], ...over,
});
const ok = (over: Partial<SyncReport> = {}): SyncReport => ({
  outcome: "ok", reason: null, fetched: 3, calendars: 1, retry_after_seconds: null, replayed: false, ...over,
});

function serve(accounts: CalendarAccounts, st: OutlookStatus = status()) {
  vi.spyOn(ipc, "integrationsStatus").mockResolvedValue(st);
  vi.spyOn(ipc, "calendarAccounts").mockResolvedValue(accounts);
  vi.spyOn(ipc, "apiBaseUrl").mockResolvedValue("http://127.0.0.1:8000");
}

async function open() {
  render(<IntegrationsDialog />);
  act(() => useIntegrationsStore.getState().setOpen(true));
  await screen.findByRole("dialog");
}

beforeEach(() => {
  useIntegrationsStore.setState(useIntegrationsStore.getInitialState(), true);
  resetDemoIntegrations();
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("helpers", () => {
  it("says Never synced when there is no sync, and shows both a failed and a last good one", () => {
    expect(syncLines({ last_sync: null, last_ok_sync: null })).toEqual(["Never synced"]);
    const good = { outcome: "ok", fetched: 1, started_at: "2026-01-01T00:00:00Z", finished_at: "2026-01-01T00:00:01Z", retry_after_seconds: null };
    const bad = { ...good, outcome: "error", fetched: 0 };
    const lines = syncLines({ last_sync: bad, last_ok_sync: good });
    expect(lines).toHaveLength(2);
    expect(lines[0]).toContain("error");
    expect(lines[1]).toContain("1 event");
    expect(syncLines({ last_sync: good, last_ok_sync: good })).toHaveLength(1);
    // The API sends two separate objects for the same sync (JSON has no shared references).
    expect(syncLines({ last_sync: good, last_ok_sync: { ...good } })).toHaveLength(1);
  });

  it("pauses Sync now only for a rate limit, and never longer than an hour", () => {
    expect(cooldownFor(ok())).toBe(0);
    expect(cooldownFor(ok({ outcome: "error" }))).toBe(0);
    expect(cooldownFor(ok({ outcome: "rate_limited", retry_after_seconds: 30 }))).toBe(30);
    expect(cooldownFor(ok({ outcome: "rate_limited", retry_after_seconds: null }))).toBe(API_RATE_LIMIT_SECONDS);
    expect(cooldownFor(ok({ outcome: "rate_limited", retry_after_seconds: 999_999 }))).toBe(3600);
    expect(cooldownFor(ok({ outcome: "rate_limited", retry_after_seconds: -5 }))).toBe(1);
  });

  it("words each outcome and builds the web address without a trailing slash", () => {
    expect(reportText(ok({ fetched: 1 }))).toBe("Synced 1 event.");
    expect(reportText(ok({ outcome: "inconclusive" }))).toContain("could not be confirmed");
    expect(webAddress("http://127.0.0.1:8000/")).toBe("http://127.0.0.1:8000/#/integrations");
  });
});

describe("guards", () => {
  it("accept the API's shapes and reject malformed ones", () => {
    expect(isCalendarAccounts(accountsOf([account()], true))).toBe(true);
    expect(isCalendarAccounts({ accounts: [account()] })).toBe(false); // the flag is required
    expect(isCalendarAccounts(accountsOf([account({ status: "weird" as never })]))).toBe(false);
    expect(isCalendarAccounts(accountsOf([account({ provider: "gmail" as never })]))).toBe(false);
    expect(isCalendarList({ synced: true, calendars: [{ id: "c", name: "n", enabled: true, demo: false }] })).toBe(true);
    expect(isCalendarList({ synced: true, calendars: [{ id: "c", name: "n" }] })).toBe(false);
    expect(isSyncReport(ok())).toBe(true);
    expect(isSyncReport({ ...ok(), outcome: "maybe" })).toBe(false);
    expect(isOutlookStatus(status())).toBe(true);
    expect(isOutlookStatus({ ...status(), listener: null })).toBe(false);
  });
});

describe("the Integrations screen", () => {
  it("shows the setup steps, and no accounts, when Outlook is not set up", async () => {
    serve(accountsOf([]), status({ state: "disconnected", configured: false, steps: ["Register an app.", "Copy the id."] }));
    await open();
    const setup = await screen.findByRole("region", { name: "Outlook setup" });
    expect(within(setup).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Register an app.", "Copy the id."]);
    expect(screen.getByText("No calendar accounts yet.")).toBeInTheDocument();
  });

  it("shows the callback and token cache state when Outlook is set up", async () => {
    serve(accountsOf([]), status({ listener: { running: false, reason: "port_unavailable" }, cache_persisted: false }));
    await open();
    expect(await screen.findByText(/not listening \(port_unavailable\)/)).toBeInTheDocument();
    expect(screen.getByText(/memory only/)).toBeInTheDocument();
  });

  it("lists accounts with the kind, status, a Demo badge for demo accounts, and 'Never synced'", async () => {
    serve(accountsOf([account({ label: "Work" }), account({ id: ID2, label: "Sandbox", demo: true, provider: "fake", tenant_kind: "unknown" })]));
    await open();
    const work = await screen.findByRole("listitem", { name: "Account Work" });
    expect(within(work).getByText("Connected")).toBeInTheDocument();
    expect(within(work).getByText("Never synced")).toBeInTheDocument();
    expect(within(work).queryByText("Demo")).toBeNull();
    expect(within(screen.getByRole("listitem", { name: "Account Sandbox" })).getByText("Demo")).toBeInTheDocument();
  });

  it("renders a hostile label as text: no element, no script", async () => {
    serve(accountsOf([account({ label: HOSTILE })]));
    await open();
    await screen.findByText(HOSTILE);
    expect(document.querySelector("img")).toBeNull();
    expect((window as unknown as { __pwned?: number }).__pwned).toBeUndefined();
  });

  it("gives an account that needs the owner a plain instruction", async () => {
    serve(accountsOf([account({ status: "expired" })]));
    await open();
    expect(await screen.findByText("Sign-in expired")).toBeInTheDocument();
    expect(screen.getByText(/Sign in again from the web app/)).toBeInTheDocument();
  });

  it("shows the web address as copy-only text, never a link, and copies it", async () => {
    serve(accountsOf([]));
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    await open();
    const address = await screen.findByText("http://127.0.0.1:8000/#/integrations");
    expect(address.closest("a")).toBeNull();
    expect(screen.queryAllByRole("link")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Copy" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("http://127.0.0.1:8000/#/integrations"));
    expect(await screen.findByText("Copied")).toBeInTheDocument();
  });

  it("says so when copying is not allowed", async () => {
    serve(accountsOf([]));
    Object.defineProperty(navigator, "clipboard", { value: { writeText: vi.fn().mockRejectedValue(new Error("no")) }, configurable: true });
    await open();
    fireEvent.click(await screen.findByRole("button", { name: "Copy" }));
    expect(await screen.findByText(/Could not copy/)).toBeInTheDocument();
  });

  it("offers the demo button only when the API says demo accounts are on", async () => {
    serve(accountsOf([], false));
    await open();
    await screen.findByText("No calendar accounts yet.");
    expect(screen.queryByRole("button", { name: "Add demo account" })).toBeNull();
    act(() => useIntegrationsStore.setState({ accounts: accountsOf([], true) }));
    expect(screen.getByRole("button", { name: "Add demo account" })).toBeInTheDocument();
  });

  it("adds a demo account with a fresh key each time", async () => {
    serve(accountsOf([], true));
    const add = vi.spyOn(ipc, "createDemoAccount").mockResolvedValue();
    await open();
    const button = await screen.findByRole("button", { name: "Add demo account" });
    fireEvent.click(button);
    fireEvent.click(button);
    await waitFor(() => expect(add).toHaveBeenCalledTimes(2));
    expect(add.mock.calls[0]?.[0]).toBe("Demo calendar");
    expect(add.mock.calls[0]?.[1]).not.toBe(add.mock.calls[1]?.[1]);
  });

  describe("sync", () => {
    it("sends a different idempotency key for every press and says what happened", async () => {
      serve(accountsOf([account()]));
      const sync = vi.spyOn(ipc, "syncCalendarAccount").mockResolvedValue(ok());
      await open();
      const row = await screen.findByRole("listitem", { name: "Account Work" });
      fireEvent.click(within(row).getByRole("button", { name: "Sync now" }));
      expect(await within(row).findByText("Synced 3 events.")).toBeInTheDocument();
      fireEvent.click(within(row).getByRole("button", { name: "Sync now" }));
      await waitFor(() => expect(sync).toHaveBeenCalledTimes(2));
      const [first, second] = sync.mock.calls.map((c) => c[1]);
      expect(first).toBeTruthy();
      expect(first).not.toBe(second);
      expect(sync.mock.calls[0]?.[0]).toBe(ID1);
    });

    it("cannot be pressed again while a sync is running", async () => {
      serve(accountsOf([account()]));
      let finish: (r: SyncReport) => void = () => undefined;
      const sync = vi.spyOn(ipc, "syncCalendarAccount").mockReturnValue(new Promise((r) => (finish = r)));
      await open();
      const row = await screen.findByRole("listitem", { name: "Account Work" });
      fireEvent.click(within(row).getByRole("button", { name: "Sync now" }));
      const busy = await within(row).findByRole("button", { name: "Syncing…" });
      expect(busy).toBeDisabled();
      fireEvent.click(busy);
      expect(sync).toHaveBeenCalledTimes(1);
      await act(async () => finish(ok()));
    });

    it.each([
      ["sync_in_progress", /already running/],
      ["unknown_account", /no longer exists/],
      ["provider_unavailable", /not available/],
      ["sync_inconclusive", /could not be confirmed/],
      ["idempotency_key_conflict", /already used/],
    ])("explains the reason %s in words", async (reason, words) => {
      serve(accountsOf([account()]));
      vi.spyOn(ipc, "syncCalendarAccount").mockRejectedValue(reason);
      await open();
      const row = await screen.findByRole("listitem", { name: "Account Work" });
      fireEvent.click(within(row).getByRole("button", { name: "Sync now" }));
      expect(await within(row).findByText(words)).toBeInTheDocument();
    });

    it("holds the button off for a provider's rate limit, then lets it back", async () => {
      serve(accountsOf([account()]));
      vi.spyOn(ipc, "syncCalendarAccount").mockResolvedValue(ok({ outcome: "rate_limited", retry_after_seconds: 2 }));
      await open();
      const row = await screen.findByRole("listitem", { name: "Account Work" });
      fireEvent.click(within(row).getByRole("button", { name: "Sync now" }));
      const waiting = await within(row).findByRole("button", { name: "Wait to sync again" });
      expect(waiting).toBeDisabled();
      expect(await within(row).findByRole("button", { name: "Sync now" }, { timeout: 4000 })).toBeEnabled();
    });

    it("holds the button off for the API's own rate limit", async () => {
      serve(accountsOf([account()]));
      vi.spyOn(ipc, "syncCalendarAccount").mockRejectedValue("rate_limited");
      await open();
      const row = await screen.findByRole("listitem", { name: "Account Work" });
      fireEvent.click(within(row).getByRole("button", { name: "Sync now" }));
      expect(await within(row).findByRole("button", { name: "Wait to sync again" })).toBeDisabled();
      const until = useIntegrationsStore.getState().coolUntil[ID1] ?? 0;
      expect(until - Date.now()).toBeGreaterThan((API_RATE_LIMIT_SECONDS - 5) * 1000);
    });
  });

  describe("remove", () => {
    it("asks first, and removes nothing until confirmed", async () => {
      serve(accountsOf([account()]));
      const remove = vi.spyOn(ipc, "removeCalendarAccount").mockResolvedValue();
      await open();
      const row = await screen.findByRole("listitem", { name: "Account Work" });
      fireEvent.click(within(row).getByRole("button", { name: "Remove" }));
      expect(remove).not.toHaveBeenCalled();
      fireEvent.click(within(row).getByRole("button", { name: "Keep" }));
      expect(remove).not.toHaveBeenCalled();
      fireEvent.click(within(row).getByRole("button", { name: "Remove" }));
      fireEvent.click(within(row).getByRole("button", { name: "Yes, remove" }));
      await waitFor(() => expect(remove).toHaveBeenCalledWith(ID1));
    });

    it("keeps the account and says why when the removal fails", async () => {
      serve(accountsOf([account()]));
      vi.spyOn(ipc, "removeCalendarAccount").mockRejectedValue("sign_out_failed");
      await open();
      const row = await screen.findByRole("listitem", { name: "Account Work" });
      fireEvent.click(within(row).getByRole("button", { name: "Remove" }));
      fireEvent.click(within(row).getByRole("button", { name: "Yes, remove" }));
      expect(await within(row).findByText(/nothing was changed/)).toBeInTheDocument();
      expect(screen.getByRole("listitem", { name: "Account Work" })).toBeInTheDocument();
    });
  });

  describe("calendars", () => {
    const list = (synced: boolean) => ({
      synced,
      calendars: synced ? [{ id: "c1000000-0000-4000-8000-000000000001", name: "Team <b>plan</b>", enabled: true, demo: false }] : [],
    });

    it("loads on open, shows switches with aria-checked, and toggles through the API", async () => {
      serve(accountsOf([account()]));
      vi.spyOn(ipc, "calendarList").mockResolvedValue(list(true));
      const toggle = vi.spyOn(ipc, "setCalendarEnabled").mockResolvedValue({ id: "c1000000-0000-4000-8000-000000000001", enabled: false });
      await open();
      const row = await screen.findByRole("listitem", { name: "Account Work" });
      fireEvent.click(within(row).getByRole("button", { name: "Calendars" }));
      const sw = await within(row).findByRole("switch", { name: /Team <b>plan<\/b>/ });
      expect(sw).toHaveAttribute("aria-checked", "true");
      expect(row.querySelector("b")).toBeNull(); // the calendar name is text
      fireEvent.click(sw);
      await waitFor(() => expect(sw).toHaveAttribute("aria-checked", "false"));
      expect(toggle).toHaveBeenCalledWith(ID1, "c1000000-0000-4000-8000-000000000001", false);
    });

    it("says calendars appear after the first sync", async () => {
      serve(accountsOf([account()]));
      vi.spyOn(ipc, "calendarList").mockResolvedValue(list(false));
      await open();
      const row = await screen.findByRole("listitem", { name: "Account Work" });
      fireEvent.click(within(row).getByRole("button", { name: "Calendars" }));
      expect(await within(row).findByText("Calendars appear after the first sync.")).toBeInTheDocument();
    });

    it("says why calendars could not be loaded", async () => {
      serve(accountsOf([account()]));
      vi.spyOn(ipc, "calendarList").mockRejectedValue("unknown_account");
      await open();
      const row = await screen.findByRole("listitem", { name: "Account Work" });
      fireEvent.click(within(row).getByRole("button", { name: "Calendars" }));
      expect(await within(row).findByText(/Could not load calendars/)).toBeInTheDocument();
    });
  });

  describe("loading, errors and stale data", () => {
    it("says why nothing loaded on the first failure", async () => {
      vi.spyOn(ipc, "integrationsStatus").mockRejectedValue("unreachable");
      vi.spyOn(ipc, "calendarAccounts").mockRejectedValue("unreachable");
      vi.spyOn(ipc, "apiBaseUrl").mockResolvedValue("http://127.0.0.1:8000");
      await open();
      expect(await screen.findByRole("alert")).toHaveTextContent(/Could not load integrations: unreachable/);
    });

    it("keeps the last accounts on screen and marks them out of date when a refresh fails", async () => {
      serve(accountsOf([account()]));
      await open();
      await screen.findByRole("listitem", { name: "Account Work" });
      vi.mocked(ipc.calendarAccounts).mockRejectedValue("unreachable");
      await act(() => useIntegrationsStore.getState().refresh());
      expect(screen.getByRole("listitem", { name: "Account Work" })).toBeInTheDocument();
      expect(screen.getByRole("alert")).toHaveTextContent(/may be out of date/);
      expect(screen.getByText(/\(may be out of date\)/)).toBeInTheDocument();
    });

    it("clears the warning when a later refresh works", async () => {
      serve(accountsOf([account()]));
      await open();
      await screen.findByRole("listitem", { name: "Account Work" });
      vi.mocked(ipc.calendarAccounts).mockRejectedValueOnce("unreachable");
      await act(() => useIntegrationsStore.getState().refresh());
      expect(screen.getByRole("alert")).toBeInTheDocument();
      await act(() => useIntegrationsStore.getState().refresh());
      expect(screen.queryByRole("alert")).toBeNull();
    });
  });

  describe("polling", () => {
    it("asks twice on open, again every round, and not at all once closed", async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      serve(accountsOf([account()]));
      await open();
      await screen.findByRole("listitem", { name: "Account Work" });
      const reads = () => vi.mocked(ipc.integrationsStatus).mock.calls.length + vi.mocked(ipc.calendarAccounts).mock.calls.length;
      expect(reads()).toBe(2);
      await act(async () => void vi.advanceTimersByTime(REFRESH_MS + 100));
      expect(reads()).toBe(4);
      act(() => useIntegrationsStore.getState().setOpen(false));
      await act(async () => void vi.advanceTimersByTime(REFRESH_MS * 5));
      expect(reads()).toBe(4);
    });

    it("does not ask before the screen is opened", () => {
      serve(accountsOf([]));
      render(<IntegrationsDialog />);
      expect(ipc.integrationsStatus).not.toHaveBeenCalled();
      expect(ipc.calendarAccounts).not.toHaveBeenCalled();
    });
  });
});

describe("where the screen is opened from", () => {
  it("has a rail button", () => {
    const { unmount } = render(<IconRail leftOpen onToggleLeft={() => undefined} onPalette={() => undefined} onConnect={() => undefined} />);
    fireEvent.click(screen.getByRole("button", { name: "Integrations" }));
    expect(useIntegrationsStore.getState().open).toBe(true);
    unmount();
  });

  it("has a command palette entry", () => {
    render(<CommandPalette open onOpenChange={() => undefined} />);
    fireEvent.click(screen.getByRole("button", { name: "Open integrations" }));
    expect(useIntegrationsStore.getState().open).toBe(true);
  });
});

describe("the demo answers (outside Tauri)", () => {
  it("give two separate demo accounts that keep their own toggles and a working sync and remove", async () => {
    const before = await ipc.calendarAccounts();
    expect(before.accounts.map((a) => a.label)).toEqual(["Demo work", "Demo personal"]);
    expect(before.demo_accounts_enabled).toBe(true);
    const first = before.accounts[0]!;
    const cal = (await ipc.calendarList(first.id)).calendars[1]!;
    await ipc.setCalendarEnabled(first.id, cal.id, true);
    expect((await ipc.calendarList(first.id)).calendars[1]!.enabled).toBe(true);
    expect((await ipc.calendarList(before.accounts[1]!.id)).synced).toBe(false); // the other is untouched
    expect((await ipc.syncCalendarAccount(before.accounts[1]!.id, "k")).outcome).toBe("ok");
    expect((await ipc.calendarList(before.accounts[1]!.id)).synced).toBe(true);
    await ipc.removeCalendarAccount(first.id);
    expect((await ipc.calendarAccounts()).accounts.map((a) => a.label)).toEqual(["Demo personal"]);
    await expect(ipc.calendarList(first.id)).rejects.toBe("unknown_account");
  });
});
