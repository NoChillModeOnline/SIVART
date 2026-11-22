import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../lib/api";
import type { CalendarConnection, CalendarProviders, ProviderInfo } from "../lib/types";
import { Integrations } from "./Integrations";

vi.mock("../state/auth", () => {
  const auth = { expire: () => undefined };
  return { useAuth: () => auth };
});

const HOSTILE = '<img src=x onerror="window.__pwned=1"> Work';
const MS_URL = "https://login.microsoftonline.com/common/oauth2/v2.0/authorize?client_id=x&state=abc";
const GOOGLE_URL = "https://accounts.google.com/o/oauth2/v2/auth?state=abc";

const ready = (over: Partial<ProviderInfo> = {}): ProviderInfo => ({
  configured: true, sign_in_available: true, listener: "listening", tokens: "encrypted", steps: [], ...over,
});
const providers = (over: Partial<CalendarProviders> = {}): CalendarProviders => ({
  outlook: ready(), google: ready(), icloud_configured: false, demo_enabled: false, attempts: [], ...over,
});
const connection = (over: Partial<CalendarConnection> = {}): CalendarConnection => ({
  id: "o1", provider: "outlook", label: "Work", kind: "work", email: "me@contoso.com", status: "connected",
  needs_sign_in: false, demo: false, last_fetch: null, last_ok_fetch: null, ...over,
});

function serve(connections: CalendarConnection[], info: CalendarProviders = providers()) {
  vi.spyOn(api, "calendarProviders").mockResolvedValue(info);
  vi.spyOn(api, "calendarConnections").mockResolvedValue({ connections });
}

const show = () => render(<MemoryRouter><Integrations /></MemoryRouter>);

beforeEach(() => vi.stubGlobal("open", vi.fn()));
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("connected accounts", () => {
  it("lists each account with its provider, confirmed email and status, as text", async () => {
    serve([
      connection({ label: HOSTILE }),
      connection({ id: "g1", provider: "google", label: "Gmail", kind: "unknown", email: "me@gmail.com" }),
      connection({ id: "g2", provider: "google", label: "Workspace", kind: "unknown", email: "me@company.example",
        status: "reconnect_required", needs_sign_in: true }),
    ]);
    const { container } = show();
    const work = await screen.findByRole("listitem", { name: `Account ${HOSTILE}` });
    expect(within(work).getByText("Outlook · me@contoso.com")).toBeVisible();
    expect(container.querySelector("img")).toBeNull();
    const second = screen.getByRole("listitem", { name: "Account Workspace" });
    expect(within(second).getByText("Google · me@company.example")).toBeVisible();
    expect(within(second).getByText("Sign-in expired")).toBeVisible();
  });

  it.each([
    ["outlook", MS_URL],
    ["google", GOOGLE_URL],
  ] as const)("reconnects a %s account on its own provider's page", async (provider, url) => {
    serve([connection({ provider, needs_sign_in: true, status: "reconnect_required" })]);
    const reconnect = vi.spyOn(api, "reconnectCalendar").mockResolvedValue({
      authorization_url: url, attempt_id: "a", expires_in_seconds: 600,
    });
    show();
    const row = await screen.findByRole("listitem", { name: "Account Work" });
    fireEvent.click(within(row).getByRole("button", { name: "Reconnect" }));
    await waitFor(() => expect(window.open).toHaveBeenCalledWith(url, "_blank", "noopener"));
    expect(reconnect).toHaveBeenCalledWith("o1");
  });

  it("refuses a reconnect address for the other provider", async () => {
    serve([connection({ provider: "google" })]);
    vi.spyOn(api, "reconnectCalendar").mockResolvedValue({
      authorization_url: MS_URL, attempt_id: "a", expires_in_seconds: 600,
    });
    show();
    const row = await screen.findByRole("listitem", { name: "Account Work" });
    fireEvent.click(within(row).getByRole("button", { name: "Reconnect" }));
    expect(await within(row).findByText(/could not be started/)).toBeVisible();
    expect(window.open).not.toHaveBeenCalled();
  });

  it("asks before disconnecting, and disconnects only that account", async () => {
    serve([connection(), connection({ id: "g1", provider: "google", label: "Gmail" })]);
    const disconnect = vi.spyOn(api, "disconnectCalendar").mockResolvedValue({ connection_id: "o1", status: "removed" });
    show();
    const row = await screen.findByRole("listitem", { name: "Account Work" });
    fireEvent.click(within(row).getByRole("button", { name: "Disconnect" }));
    fireEvent.click(within(row).getByRole("button", { name: "Keep" }));
    expect(disconnect).not.toHaveBeenCalled();
    fireEvent.click(within(row).getByRole("button", { name: "Disconnect" }));
    fireEvent.click(within(row).getByRole("button", { name: "Yes, disconnect" }));
    await waitFor(() => expect(disconnect).toHaveBeenCalledWith("o1"));
    expect(disconnect).toHaveBeenCalledTimes(1);
  });

  it("says why a disconnect failed", async () => {
    serve([connection()]);
    vi.spyOn(api, "disconnectCalendar").mockRejectedValue(new ApiError(503, "sign_out_failed"));
    show();
    const row = await screen.findByRole("listitem", { name: "Account Work" });
    fireEvent.click(within(row).getByRole("button", { name: "Disconnect" }));
    fireEvent.click(within(row).getByRole("button", { name: "Yes, disconnect" }));
    expect(await within(row).findByText(/was not disconnected/)).toBeVisible();
  });

  it("turns calendars on and off", async () => {
    serve([connection()]);
    vi.spyOn(api, "calendarSources").mockResolvedValue({
      loaded: true, calendars: [{ id: "k1", name: "Team", is_default: false, enabled: false }],
    });
    const toggle = vi.spyOn(api, "setCalendarEnabled").mockResolvedValue({ id: "k1", enabled: true });
    show();
    const row = await screen.findByRole("listitem", { name: "Account Work" });
    fireEvent.click(within(row).getByRole("button", { name: "Calendars" }));
    const sw = await within(row).findByRole("switch", { name: "Show calendar Team" });
    fireEvent.click(sw);
    await waitFor(() => expect(sw).toHaveAttribute("aria-checked", "true"));
    expect(toggle).toHaveBeenCalledWith("o1", "k1", true);
  });
});

describe("connecting", () => {
  it("connects an Outlook account with an optional email hint and opens only Microsoft", async () => {
    serve([]);
    const start = vi.spyOn(api, "connectCalendar").mockResolvedValue({
      authorization_url: MS_URL, attempt_id: "a", expires_in_seconds: 600,
    });
    show();
    const card = await screen.findByLabelText("Connect Outlook account");
    fireEvent.change(within(card).getByLabelText("Name for this account"), { target: { value: " Client " } });
    fireEvent.change(within(card).getByLabelText(/Email/), { target: { value: "me@client.example" } });
    fireEvent.click(within(card).getByRole("button", { name: "Connect Outlook account" }));
    await waitFor(() => expect(window.open).toHaveBeenCalledWith(MS_URL, "_blank", "noopener"));
    expect(start).toHaveBeenCalledWith("outlook", { label: "Client", login_hint: "me@client.example", kind: "work" });
  });

  it("connects a Google account and opens only Google's consent page", async () => {
    serve([]);
    const start = vi.spyOn(api, "connectCalendar").mockResolvedValue({
      authorization_url: GOOGLE_URL, attempt_id: "a", expires_in_seconds: 600,
    });
    show();
    const card = await screen.findByLabelText("Connect Google account");
    fireEvent.change(within(card).getByLabelText("Name for this account"), { target: { value: "Gmail" } });
    fireEvent.click(within(card).getByRole("button", { name: "Connect Google account" }));
    await waitFor(() => expect(window.open).toHaveBeenCalledWith(GOOGLE_URL, "_blank", "noopener"));
    expect(start).toHaveBeenCalledWith("google", { label: "Gmail", login_hint: null });
  });

  it("refuses a sign-in address on another host", async () => {
    serve([]);
    vi.spyOn(api, "connectCalendar").mockResolvedValue({
      authorization_url: "https://evil.example/login", attempt_id: "a", expires_in_seconds: 600,
    });
    show();
    const card = await screen.findByLabelText("Connect Google account");
    fireEvent.change(within(card).getByLabelText("Name for this account"), { target: { value: "G" } });
    fireEvent.click(within(card).getByRole("button", { name: "Connect Google account" }));
    expect(await within(card).findByText(/could not be started/)).toBeVisible();
    expect(window.open).not.toHaveBeenCalled();
  });

  it("shows setup steps for a provider that is not configured", async () => {
    serve([], providers({ google: ready({ configured: false, steps: ["Create a Desktop app OAuth client."] }) }));
    show();
    const card = await screen.findByLabelText("Connect Google account");
    expect(within(card).getByText("Create a Desktop app OAuth client.")).toBeVisible();
    expect(within(card).queryByRole("button", { name: "Connect Google account" })).toBeNull();
  });

  it("warns when tokens cannot be kept encrypted", async () => {
    serve([], providers({ outlook: ready({ tokens: "memory_only" }) }));
    show();
    const card = await screen.findByLabelText("Connect Outlook account");
    expect(within(card).getByText(/in memory only/)).toBeVisible();
  });

  it("shows how recent sign-ins ended", async () => {
    serve([], providers({
      attempts: [{ attempt_id: "a", provider: "google", label: "Gmail", status: "consent_required",
        connection_id: null, started_at: "2026-11-17T09:00:00Z" }],
    }));
    show();
    expect(await screen.findByText(/Gmail \(Google\): permission is needed/)).toBeVisible();
  });
});
