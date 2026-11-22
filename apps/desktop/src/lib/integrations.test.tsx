import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { IntegrationsDialog } from "../components/IntegrationsDialog";
import { CommandPalette } from "../layouts/CommandPalette";
import { IconRail } from "../layouts/IconRail";
import { useIntegrationsStore } from "../store/useIntegrationsStore";
import { resetDemoIntegrations } from "./demo";
import { isCalendarAccounts, isCalendarList, isCalendarProviders, isMonthRefresh } from "./guards";
import {
  API_RATE_LIMIT_SECONDS,
  REFRESH_MS,
  cooldownFor,
  loadedLine,
  refreshText,
  thisMonth,
  webAddress,
  whoText,
} from "./integrations";
import { ipc } from "./ipc";
import type { CalendarAccount, CalendarAccounts, CalendarProviders, MonthRefresh, ProviderInfo } from "./types";

const ID1 = "a1000000-0000-4000-8000-000000000001";
const HOSTILE = '<img src=x onerror="window.__pwned=1"> Work';

const account = (over: Partial<CalendarAccount> = {}): CalendarAccount => ({
  id: ID1, provider: "outlook", label: "Work", kind: "work", email: "me@contoso.com", status: "connected",
  needs_sign_in: false, demo: false, last_fetch: null, last_ok_fetch: null, ...over,
});
const accountsOf = (connections: CalendarAccount[]): CalendarAccounts => ({ connections });
const info = (over: Partial<ProviderInfo> = {}): ProviderInfo => ({
  configured: true, sign_in_available: true, listener: "listening", tokens: "encrypted", steps: [], ...over,
});
const providers = (over: Partial<CalendarProviders> = {}): CalendarProviders => ({
  outlook: info(), google: info(), icloud_configured: false, demo_enabled: false, attempts: [], ...over,
});
const refreshed = (over: Partial<MonthRefresh["connections"][number]> = {}): MonthRefresh => ({
  month: "2026-11",
  connections: [{ connection_id: ID1, state: "fetched", outcome: "ok", retry_after_seconds: null, loaded_at: null, ...over }],
});

function serve(accounts: CalendarAccounts, st: CalendarProviders = providers()) {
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
  it("say who an account is and when it last loaded", () => {
    expect(whoText(account())).toBe("Outlook · me@contoso.com");
    expect(whoText(account({ provider: "google", email: null }))).toBe("Google");
    expect(loadedLine(account())).toBe("Not loaded yet");
    const ok = { month: "2026-11", outcome: "ok", finished_at: "2026-11-01T00:00:00Z", retry_after_seconds: null };
    expect(loadedLine(account({ last_ok_fetch: ok }))).toContain("2026-11");
  });

  it("pause Refresh only for a rate limit, and never longer than an hour", () => {
    expect(cooldownFor(refreshed())).toBe(0);
    expect(cooldownFor(refreshed({ state: "failed", outcome: "rate_limited", retry_after_seconds: 30 }))).toBe(30);
    expect(cooldownFor(refreshed({ state: "failed", outcome: "rate_limited" }))).toBe(API_RATE_LIMIT_SECONDS);
    expect(cooldownFor(refreshed({ state: "failed", outcome: "rate_limited", retry_after_seconds: 99_999 }))).toBe(3600);
  });

  it("word each refresh and build the month and web address", () => {
    expect(refreshText(refreshed())).toBe("Refreshed 2026-11.");
    expect(refreshText(refreshed({ state: "needs_sign_in" }))).toMatch(/Reconnect/);
    expect(refreshText(refreshed({ state: "pending", outcome: null }))).toMatch(/Still loading/);
    expect(refreshText(refreshed({ state: "failed", outcome: "unavailable" }))).toBe("The refresh failed.");
    expect(thisMonth(new Date(2026, 0, 5))).toBe("2026-01");
    expect(webAddress("http://127.0.0.1:8000/")).toBe("http://127.0.0.1:8000/#/integrations");
  });
});

describe("guards", () => {
  it("accept the API's shapes and reject malformed ones", () => {
    expect(isCalendarAccounts(accountsOf([account()]))).toBe(true);
    expect(isCalendarAccounts({ connections: [{ ...account(), status: "expired" }] })).toBe(false);
    expect(isCalendarAccounts({ connections: [{ ...account(), provider: "fake" }] })).toBe(false);
    expect(isCalendarList({ loaded: true, calendars: [{ id: "c", name: "n", is_default: true, enabled: true }] })).toBe(true);
    expect(isCalendarList({ synced: true, calendars: [] })).toBe(false);
    expect(isCalendarProviders(providers())).toBe(true);
    expect(isCalendarProviders({ ...providers(), google: { configured: true } })).toBe(false);
    expect(isMonthRefresh(refreshed())).toBe(true);
    expect(isMonthRefresh(refreshed({ state: "syncing" as never }))).toBe(false);
  });
});

describe("the Integrations screen", () => {
  it("shows each provider's setup steps when nothing is set up", async () => {
    serve(accountsOf([]), providers({
      outlook: info({ configured: false, steps: ["Register an Entra app."] }),
      google: info({ configured: false, steps: ["Create a Desktop OAuth client."] }),
    }));
    await open();
    expect(await screen.findByText("Register an Entra app.")).toBeInTheDocument();
    expect(screen.getByText("Create a Desktop OAuth client.")).toBeInTheDocument();
    expect(screen.getByText("No calendar accounts yet.")).toBeInTheDocument();
  });

  it("says how tokens are kept for each provider", async () => {
    serve(accountsOf([]), providers({ google: info({ tokens: "memory_only" }) }));
    await open();
    expect(await screen.findByText(/Outlook: ready to connect from the web app · tokens encrypted/)).toBeInTheDocument();
    expect(screen.getByText(/Google: .*tokens in memory only/)).toBeInTheDocument();
  });

  it("lists Outlook and Google accounts with provider, email and status, as text", async () => {
    serve(accountsOf([
      account({ label: HOSTILE }),
      account({ id: "b2000000-0000-4000-8000-000000000002", provider: "google", label: "Gmail", email: "me@gmail.com",
        status: "reconnect_required", needs_sign_in: true }),
    ]));
    await open();
    const work = await screen.findByRole("listitem", { name: `Account ${HOSTILE}` });
    expect(within(work).getByText("Outlook · me@contoso.com")).toBeInTheDocument();
    expect(document.querySelector("[role=dialog] img")).toBeNull();
    const gmail = screen.getByRole("listitem", { name: "Account Gmail" });
    expect(within(gmail).getByText("Sign-in expired")).toBeInTheDocument();
    expect(within(gmail).getByText(/Reconnect it from the web app/)).toBeInTheDocument();
  });

  it("shows the web address as copy-only text, never a link", async () => {
    serve(accountsOf([]));
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    await open();
    const address = await screen.findByText("http://127.0.0.1:8000/#/integrations");
    expect(address.closest("a")).toBeNull();
    expect(screen.queryAllByRole("link")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Copy" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("http://127.0.0.1:8000/#/integrations"));
  });

  it("offers the demo button only when the API says sample accounts are on, with a fresh key each time", async () => {
    serve(accountsOf([]), providers({ demo_enabled: false }));
    await open();
    await screen.findByText("No calendar accounts yet.");
    expect(screen.queryByRole("button", { name: "Add demo account" })).toBeNull();
    const add = vi.spyOn(ipc, "createDemoAccount").mockResolvedValue();
    act(() => useIntegrationsStore.setState({ status: providers({ demo_enabled: true }) }));
    const button = screen.getByRole("button", { name: "Add demo account" });
    fireEvent.click(button);
    fireEvent.click(button);
    await waitFor(() => expect(add).toHaveBeenCalledTimes(2));
    expect(add.mock.calls[0]?.[1]).not.toBe(add.mock.calls[1]?.[1]);
  });

  it("refreshes this month for one account with a fresh key per press", async () => {
    serve(accountsOf([account()]));
    const refresh = vi.spyOn(ipc, "refreshCalendarAccount").mockResolvedValue(refreshed());
    await open();
    const row = await screen.findByRole("listitem", { name: "Account Work" });
    fireEvent.click(within(row).getByRole("button", { name: "Refresh this month" }));
    expect(await within(row).findByText("Refreshed 2026-11.")).toBeInTheDocument();
    fireEvent.click(within(row).getByRole("button", { name: "Refresh this month" }));
    await waitFor(() => expect(refresh).toHaveBeenCalledTimes(2));
    expect(refresh.mock.calls[0]?.[0]).toBe(ID1);
    expect(refresh.mock.calls[0]?.[1]).toMatch(/^\d{4}-\d{2}$/);
    expect(refresh.mock.calls[0]?.[2]).not.toBe(refresh.mock.calls[1]?.[2]);
  });

  it("waits out a rate limit before allowing another refresh", async () => {
    serve(accountsOf([account()]));
    vi.spyOn(ipc, "refreshCalendarAccount").mockResolvedValue(
      refreshed({ state: "failed", outcome: "rate_limited", retry_after_seconds: 120 }));
    await open();
    const row = await screen.findByRole("listitem", { name: "Account Work" });
    fireEvent.click(within(row).getByRole("button", { name: "Refresh this month" }));
    expect(await within(row).findByRole("button", { name: "Wait to refresh again" })).toBeDisabled();
  });

  it("asks before disconnecting and disconnects only that account", async () => {
    serve(accountsOf([account()]));
    const remove = vi.spyOn(ipc, "removeCalendarAccount").mockResolvedValue();
    await open();
    const row = await screen.findByRole("listitem", { name: "Account Work" });
    fireEvent.click(within(row).getByRole("button", { name: "Disconnect" }));
    fireEvent.click(within(row).getByRole("button", { name: "Keep" }));
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(within(row).getByRole("button", { name: "Disconnect" }));
    fireEvent.click(within(row).getByRole("button", { name: "Yes, disconnect" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith(ID1));
  });

  it("lists calendars after the first load and switches them", async () => {
    serve(accountsOf([account()]));
    vi.spyOn(ipc, "calendarList").mockResolvedValue({
      loaded: true, calendars: [{ id: "c1", name: "Team", is_default: false, enabled: false }],
    });
    const toggle = vi.spyOn(ipc, "setCalendarEnabled").mockResolvedValue({ id: "c1", enabled: true });
    await open();
    const row = await screen.findByRole("listitem", { name: "Account Work" });
    fireEvent.click(within(row).getByRole("button", { name: "Calendars" }));
    const sw = await within(row).findByRole("switch", { name: "Show calendar Team" });
    fireEvent.click(sw);
    await waitFor(() => expect(sw).toHaveAttribute("aria-checked", "true"));
    expect(toggle).toHaveBeenCalledWith(ID1, "c1", true);
  });

  it("keeps the last accounts and marks them out of date when a refresh fails", async () => {
    serve(accountsOf([account()]));
    await open();
    await screen.findByRole("listitem", { name: "Account Work" });
    vi.mocked(ipc.calendarAccounts).mockRejectedValue("unreachable");
    await act(() => useIntegrationsStore.getState().refresh());
    expect(screen.getByRole("listitem", { name: "Account Work" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent(/may be out of date/);
  });

  it("polls only while open", async () => {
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
  it("give two separate demo accounts with their own toggles, refresh and disconnect", async () => {
    const before = await ipc.calendarAccounts();
    expect(before.connections.map((a) => a.label)).toEqual(["Demo work", "Demo personal"]);
    const [first, second] = before.connections as [CalendarAccount, CalendarAccount];
    const cal = (await ipc.calendarList(first.id)).calendars[1]!;
    await ipc.setCalendarEnabled(first.id, cal.id, true);
    expect((await ipc.calendarList(first.id)).calendars[1]!.enabled).toBe(true);
    expect((await ipc.calendarList(second.id)).loaded).toBe(false);
    expect((await ipc.refreshCalendarAccount(second.id, "2026-11", "k")).connections[0]!.state).toBe("fetched");
    expect((await ipc.calendarList(second.id)).loaded).toBe(true);
    await ipc.removeCalendarAccount(first.id);
    expect((await ipc.calendarAccounts()).connections.map((a) => a.label)).toEqual(["Demo personal"]);
    await expect(ipc.calendarList(first.id)).rejects.toBe("unknown_connection");
  });
});
