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
  configured: true, sign_in_available: true, listener: "listening", tokens: "encrypted", steps: [],
  source: "env", credentials: null, redirect_uri: "http://127.0.0.1:8765/integrations/outlook/callback", ...over,
});
const unset = (over: Partial<ProviderInfo> = {}): ProviderInfo =>
  ready({ configured: false, sign_in_available: false, listener: "not_started", source: null, ...over });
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

const GUID = "0f1e2d3c-4b5a-4968-8776-655443322110";
const TENANT = "7c9e6679-7425-40de-944b-e07fc1f90ae7";
const G_ID ="1234567890-abcdefghijklmnop.apps.googleusercontent.com";
const G_SECRET = "GOCSPX-abcdefgh_ijkl-mnop"; // pragma: allowlist secret

describe("setup guide", () => {
  it("walks Outlook setup with the exact return address to copy", async () => {
    serve([], providers({ outlook: unset() }));
    const copy = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText: copy } });
    show();
    const card = await screen.findByLabelText("Connect Outlook account");
    expect(within(card).getByText("http://127.0.0.1:8765/integrations/outlook/callback")).toBeVisible();
    expect(within(card).getByText("Calendars.ReadBasic")).toBeVisible();
    fireEvent.click(within(card).getByRole("button", { name: "Copy redirect address" }));
    await waitFor(() => expect(copy).toHaveBeenCalledWith("http://127.0.0.1:8765/integrations/outlook/callback"));
    expect(await within(card).findByText("Copied")).toBeVisible();
  });

  it("shows no empty redirect address when an older API does not send one", async () => {
    const old = unset();
    delete (old as { redirect_uri?: unknown }).redirect_uri;
    serve([], providers({ outlook: old }));
    show();
    const card = await screen.findByLabelText("Connect Outlook account");
    expect(within(card).queryByRole("button", { name: "Copy redirect address" })).toBeNull();
  });

  it("names the provider consoles as text to copy and links to none of them", async () => {
    serve([], providers({ outlook: unset(), google: unset() }));
    const copy = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText: copy } });
    const { container } = show();
    await screen.findByLabelText("Connect Google account");
    const addresses = [
      "https://entra.microsoft.com/",
      "https://console.cloud.google.com/apis/library/calendar-json.googleapis.com",
      "https://console.cloud.google.com/apis/credentials",
    ];
    for (const address of addresses) expect(screen.getByText(address)).toBeVisible();
    // No link on the page goes anywhere outside this app: the GUI opens only sign-in hosts.
    expect(container.querySelectorAll('a[href^="http"]')).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Copy Microsoft Entra address" }));
    await waitFor(() => expect(copy).toHaveBeenCalledWith("https://entra.microsoft.com/"));
  });

  it("saves an Outlook application id, then shows the connect form", async () => {
    const info = providers({ outlook: unset() });
    vi.spyOn(api, "calendarProviders").mockResolvedValueOnce(info).mockResolvedValue(
      providers({ outlook: ready({ source: "saved", credentials: "encrypted" }) }),
    );
    vi.spyOn(api, "calendarConnections").mockResolvedValue({ connections: [] });
    const save = vi.spyOn(api, "saveCalendarCredentials").mockResolvedValue(
      ready({ source: "saved", credentials: "encrypted" }),
    );
    show();
    const card = await screen.findByLabelText("Connect Outlook account");
    const button = within(card).getByRole("button", { name: "Save and continue" });
    expect(button).toBeDisabled();
    fireEvent.change(within(card).getByLabelText("Application (client) ID"), { target: { value: ` ${GUID} ` } });
    fireEvent.click(button);
    await waitFor(() => expect(save).toHaveBeenCalledWith("outlook", { client_id: GUID }));
    expect(await within(card).findByRole("button", { name: "Connect Outlook account" })).toBeVisible();
    expect(within(card).getByText(/Sign-in app saved on this computer \(encrypted\)/)).toBeVisible();
  });

  it("sends a directory (tenant) id too when the app is single-tenant, and only then", async () => {
    serve([], providers({ outlook: unset(), google: unset() }));
    const save = vi.spyOn(api, "saveCalendarCredentials").mockResolvedValue(unset());
    show();
    const card = await screen.findByLabelText("Connect Outlook account");
    expect(within(screen.getByLabelText("Connect Google account")).queryByLabelText(/tenant/i)).toBeNull();
    fireEvent.change(within(card).getByLabelText("Application (client) ID"), { target: { value: GUID } });
    fireEvent.change(within(card).getByLabelText(/Directory \(tenant\) ID/), { target: { value: ` ${TENANT} ` } });
    fireEvent.click(within(card).getByRole("button", { name: "Save and continue" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith("outlook", { client_id: GUID, tenant: TENANT }));
    await waitFor(() => expect(within(card).getByLabelText(/Directory \(tenant\) ID/)).toHaveValue(""));
  });

  it("saves a Google id and secret, keeps the secret hidden, and forgets both after saving", async () => {
    serve([], providers({ google: unset() }));
    const save = vi.spyOn(api, "saveCalendarCredentials").mockResolvedValue(unset());
    show();
    const card = await screen.findByLabelText("Connect Google account");
    const secret = within(card).getByLabelText("Client secret");
    expect(secret).toHaveAttribute("type", "password");
    expect(secret).toHaveAttribute("autocomplete", "off");
    const button = within(card).getByRole("button", { name: "Save and continue" });
    fireEvent.change(within(card).getByLabelText("Client ID"), { target: { value: G_ID } });
    expect(button).toBeDisabled(); // the secret is still empty
    fireEvent.change(secret, { target: { value: G_SECRET } });
    fireEvent.click(button);
    await waitFor(() => expect(save).toHaveBeenCalledWith("google", { client_id: G_ID, client_secret: G_SECRET }));
    await waitFor(() => expect(within(card).getByLabelText("Client secret")).toHaveValue(""));
    expect(within(card).getByLabelText("Client ID")).toHaveValue("");
  });

  it("says why a save was refused and never prints what was pasted", async () => {
    serve([], providers({ google: unset() }));
    vi.spyOn(api, "saveCalendarCredentials").mockRejectedValue(new ApiError(422, "invalid_credentials"));
    const { container } = show();
    const card = await screen.findByLabelText("Connect Google account");
    fireEvent.change(within(card).getByLabelText("Client ID"), { target: { value: "wrong" } });
    fireEvent.change(within(card).getByLabelText("Client secret"), { target: { value: G_SECRET } });
    fireEvent.click(within(card).getByRole("button", { name: "Save and continue" }));
    expect(await within(card).findByText(/does not look right/)).toBeVisible();
    expect(container.textContent).not.toContain(G_SECRET);
  });

  it("explains a refusal because the ids are already set in .env", async () => {
    serve([], providers({ outlook: unset() }));
    vi.spyOn(api, "saveCalendarCredentials").mockRejectedValue(new ApiError(409, "configured_in_env"));
    show();
    const card = await screen.findByLabelText("Connect Outlook account");
    fireEvent.change(within(card).getByLabelText("Application (client) ID"), { target: { value: GUID } });
    fireEvent.click(within(card).getByRole("button", { name: "Save and continue" }));
    expect(await within(card).findByText(/set in \.env/)).toBeVisible();
  });
});

describe("saved sign-in apps", () => {
  it("says where the ids came from, and offers no removal for .env", async () => {
    serve([], providers());
    show();
    const card = await screen.findByLabelText("Connect Outlook account");
    expect(within(card).getByText("Set in .env.")).toBeVisible();
    expect(within(card).queryByRole("button", { name: "Remove" })).toBeNull();
  });

  it("warns when saved ids are kept in memory only", async () => {
    serve([], providers({ outlook: ready({ source: "saved", credentials: "memory_only" }) }));
    show();
    const card = await screen.findByLabelText("Connect Outlook account");
    expect(within(card).getByText(/kept in memory only: enter it again after a restart/)).toBeVisible();
  });

  it("asks before removing, and removes only that provider's ids", async () => {
    serve([], providers({ outlook: ready({ source: "saved", credentials: "encrypted" }) }));
    const remove = vi.spyOn(api, "removeCalendarCredentials").mockResolvedValue(unset());
    show();
    const card = await screen.findByLabelText("Connect Outlook account");
    fireEvent.click(within(card).getByRole("button", { name: "Remove" }));
    fireEvent.click(within(card).getByRole("button", { name: "Keep" }));
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(within(card).getByRole("button", { name: "Remove" }));
    fireEvent.click(within(card).getByRole("button", { name: "Yes, remove" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("outlook"));
    expect(remove).toHaveBeenCalledTimes(1);
  });

  it("says when accounts still use the ids", async () => {
    serve([connection()], providers({ outlook: ready({ source: "saved", credentials: "encrypted" }) }));
    vi.spyOn(api, "removeCalendarCredentials").mockRejectedValue(new ApiError(409, "accounts_connected"));
    show();
    const card = await screen.findByLabelText("Connect Outlook account");
    fireEvent.click(within(card).getByRole("button", { name: "Remove" }));
    fireEvent.click(within(card).getByRole("button", { name: "Yes, remove" }));
    expect(await within(card).findByText(/Disconnect the accounts that use these first/)).toBeVisible();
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

  it("keeps the .env setup steps for a provider that is not configured, behind a disclosure", async () => {
    serve([], providers({ google: unset({ steps: ["Create a Desktop app OAuth client."] }) }));
    show();
    const card = await screen.findByLabelText("Connect Google account");
    expect(within(card).getByText("Prefer to use .env?")).toBeVisible();
    expect(within(card).getByText("Create a Desktop app OAuth client.")).toBeInTheDocument();
    expect(within(card).queryByRole("button", { name: "Connect Google account" })).toBeNull();
  });

  it("connects with one click: the account is named after its provider, then numbered", async () => {
    serve([connection()]);
    const start = vi.spyOn(api, "connectCalendar").mockResolvedValue({
      authorization_url: MS_URL, attempt_id: "a", expires_in_seconds: 600,
    });
    show();
    const card = await screen.findByLabelText("Connect Outlook account");
    expect(within(card).getByLabelText("Name for this account")).toHaveAttribute("placeholder", "Outlook 2");
    fireEvent.click(within(card).getByRole("button", { name: "Connect Outlook account" }));
    await waitFor(() => expect(window.open).toHaveBeenCalledWith(MS_URL, "_blank", "noopener"));
    expect(start).toHaveBeenCalledWith("outlook", { label: "Outlook 2", login_hint: null, kind: "work" });
  });

  it("tucks the email and account type under Options", async () => {
    serve([]);
    show();
    const card = await screen.findByLabelText("Connect Outlook account");
    const options = within(card).getByText("Options").closest("details");
    expect(options).not.toBeNull();
    expect(options).not.toHaveAttribute("open");
    expect(options).toContainElement(within(card).getByLabelText(/Email/));
    expect(options).toContainElement(within(card).getByLabelText("Account type"));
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
