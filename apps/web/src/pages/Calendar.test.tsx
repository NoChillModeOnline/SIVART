import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiError, api } from "../lib/api";
import { monthKeyOf } from "../lib/calendar";
import type { CalendarConnection, CalendarMonth, MonthEvent, Run } from "../lib/types";
import { Calendar } from "./Calendar";

const HOSTILE = '<img src=x onerror="alert(1)">';
const now = new Date();
const MONTH = monthKeyOf(now);
const at = (hour: number) => new Date(now.getFullYear(), now.getMonth(), now.getDate(), hour).toISOString();

const connection = (over: Partial<CalendarConnection>): CalendarConnection => ({
  id: "c", provider: "outlook", label: "Work", kind: "work", email: null, status: "connected",
  needs_sign_in: false, demo: false, last_fetch: null, last_ok_fetch: null, ...over,
});
const event = (over: Partial<MonthEvent>): MonthEvent => ({
  connection_id: "o", calendar_id: "cal-o", provider_event_id: "e", series_id: null, title: "Standup",
  location: null, all_day: false, starts_at: at(9), ends_at: at(10), start_date: null, end_date: null,
  time_zone: "UTC", web_link: null, meeting_link: null, ...over,
});
const outlook = connection({ id: "o", label: "Work", email: "me@work.example" });
const google = connection({ id: "g", provider: "google", label: "Gmail", kind: "unknown", email: "me@gmail.com" });

function serve(connections: CalendarConnection[], month: Partial<CalendarMonth>) {
  vi.spyOn(api, "calendarConnections").mockResolvedValue({ connections });
  // The server answers per account: each call gets only that account's part.
  vi.spyOn(api, "calendarMonth").mockImplementation(async (m, id) => ({
    month: m,
    connections: (month.connections ?? []).filter((c) => c.connection_id === id),
    events: (month.events ?? []).filter((e) => e.connection_id === id),
    truncated: false,
  }));
  vi.spyOn(api, "calendarSources").mockImplementation(async (id) => ({
    loaded: true,
    calendars: [{ id: `cal-${id}`, name: id === "g" ? "Family" : "Calendar", is_default: true, enabled: true }],
  }));
}

function show() {
  return render(
    <MemoryRouter>
      <Routes>
        <Route index element={<Calendar />} />
        <Route path="/runs/test-run" element={<h1>Run report</h1>} />
      </Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => vi.stubGlobal("open", vi.fn()));
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("shows a loading state, then an empty state that points to Integrations", async () => {
  serve([], {});
  show();
  expect(screen.getByRole("status")).toHaveTextContent("Loading calendar");
  expect(await screen.findByRole("link", { name: "Integrations" })).toBeVisible();
});

it("shows Outlook and Google events together with source, times and only https join links", async () => {
  serve([outlook, google], {
    connections: [
      { connection_id: "o", state: "fetched", outcome: "ok", retry_after_seconds: null, loaded_at: null, truncated: false },
      { connection_id: "g", state: "fetched", outcome: "ok", retry_after_seconds: null, loaded_at: null, truncated: false },
    ],
    events: [
      event({ provider_event_id: "s", meeting_link: "https://teams.microsoft.com/l/x" }),
      event({ connection_id: "g", calendar_id: "cal-g", provider_event_id: "d", title: "Dentist",
        starts_at: at(14), ends_at: at(15), location: "Main St", meeting_link: "javascript:alert(1)" }),
    ],
  });
  show();
  const list = await screen.findByRole("list", { name: "Events" });
  const standup = within(list).getByText("Standup").closest("li")!;
  const dentist = within(list).getByText("Dentist").closest("li")!;
  expect(within(standup).getByRole("link", { name: "Join meeting" })).toHaveAttribute("href", "https://teams.microsoft.com/l/x");
  expect(within(dentist).queryByRole("link", { name: "Join meeting" })).toBeNull();
  expect(within(standup).getByText(/Work · Outlook · me@work\.example/)).toBeVisible();
  expect(await within(dentist).findByText(/Gmail · Google · me@gmail\.com · Family/)).toBeVisible();
  expect(within(dentist).getByText("Main St")).toBeVisible();
  expect(within(standup).getByText(/–/)).toBeVisible();
});

it("filters by account and by calendar", async () => {
  serve([outlook, google], {
    events: [event({}), event({ connection_id: "g", calendar_id: "cal-g", provider_event_id: "d", title: "Dentist" })],
  });
  show();
  const list = await screen.findByRole("list", { name: "Events" });
  fireEvent.change(screen.getByRole("combobox", { name: "Account" }), { target: { value: "g" } });
  expect(within(list).queryByText("Standup")).toBeNull();
  expect(within(list).getByText("Dentist")).toBeVisible();
  fireEvent.change(screen.getByRole("combobox", { name: "Account" }), { target: { value: "" } });
  await waitFor(() => expect(screen.getByRole("option", { name: "Family — Gmail" })).toBeInTheDocument());
  fireEvent.change(screen.getByRole("combobox", { name: "Calendar" }), { target: { value: "cal-o" } });
  expect(within(screen.getByRole("list", { name: "Events" })).queryByText("Dentist")).toBeNull();
});

it("shows a reconnect state for an expired account while the others keep their events", async () => {
  const expired = { ...outlook, status: "reconnect_required" as const, needs_sign_in: true };
  serve([expired, google], {
    connections: [
      { connection_id: "o", state: "needs_sign_in", outcome: null, retry_after_seconds: null, loaded_at: null, truncated: false },
      { connection_id: "g", state: "fetched", outcome: "ok", retry_after_seconds: null, loaded_at: null, truncated: false },
    ],
    events: [event({ connection_id: "g", calendar_id: "cal-g", title: "Dentist" })],
  });
  const reconnect = vi.spyOn(api, "reconnectCalendar").mockResolvedValue({
    authorization_url: "https://login.microsoftonline.com/common/oauth2/v2.0/authorize?x=1",
    attempt_id: "a", expires_in_seconds: 600,
  });
  show();
  const list = await screen.findByRole("list", { name: "Events" });
  expect(within(list).getByText("Dentist")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Reconnect Work" }));
  await waitFor(() => expect(window.open).toHaveBeenCalledWith(
    "https://login.microsoftonline.com/common/oauth2/v2.0/authorize?x=1", "_blank", "noopener"));
  expect(reconnect).toHaveBeenCalledWith("o");
});

it("never opens a reconnect address on another host", async () => {
  const expired = { ...google, status: "reconnect_required" as const, needs_sign_in: true };
  serve([expired], {});
  vi.spyOn(api, "reconnectCalendar").mockResolvedValue({
    authorization_url: "https://evil.example/o/oauth2/v2/auth", attempt_id: "a", expires_in_seconds: 600,
  });
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Reconnect Gmail" }));
  await waitFor(() => expect(screen.getByText(/Sign-in could not be started/)).toBeVisible());
  expect(window.open).not.toHaveBeenCalled();
});

it("reports a provider outage per account and renders provider text as text", async () => {
  serve([outlook], {
    connections: [{ connection_id: "o", state: "failed", outcome: "unavailable", retry_after_seconds: null, loaded_at: null, truncated: false }],
    events: [event({ title: HOSTILE })],
  });
  const { container } = show();
  expect(await screen.findByText(/Work could not be loaded just now/)).toBeVisible();
  expect((await screen.findAllByText(HOSTILE)).length).toBeGreaterThan(0);
  expect(container.querySelector("img")).toBeNull();
});

it("moves between months and loads each one", async () => {
  serve([outlook], {});
  show();
  await screen.findByRole("grid");
  fireEvent.click(screen.getByRole("button", { name: "Next month" }));
  await waitFor(() => expect(api.calendarMonth).toHaveBeenCalledTimes(2));
  const asked = vi.mocked(api.calendarMonth).mock.calls.map(([m]) => m);
  expect(asked[0]).toBe(MONTH);
  expect(asked[1]).not.toBe(MONTH);
});

it("says when a month has no events", async () => {
  serve([outlook], {});
  show();
  expect(await screen.findByText(/No events in/)).toBeVisible();
});

it("refreshes with a fresh key and prepares the selected day", async () => {
  serve([outlook], { events: [event({})] });
  const refresh = vi.spyOn(api, "refreshCalendarMonth").mockResolvedValue({ month: MONTH, connections: [] });
  const create = vi.spyOn(api, "createRun").mockResolvedValue({ id: "test-run" } as Run);
  show();
  await screen.findByRole("list", { name: "Events" });
  fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
  await waitFor(() => expect(refresh).toHaveBeenCalledWith(MONTH, expect.any(String)));
  await waitFor(() => expect(api.calendarMonth).toHaveBeenCalledTimes(2)); // read back with GET
  fireEvent.click(screen.getByRole("button", { name: "Prepare" }));
  expect(await screen.findByRole("heading", { name: "Run report" })).toBeVisible();
  expect(create).toHaveBeenCalledWith("meeting-prep", expect.objectContaining({ account_ids: [] }));
});

it("shows each account as soon as it answers, so a slow one never holds up another", async () => {
  serve([outlook, google], { events: [event({ title: "Quick" })] });
  let finish: (m: CalendarMonth) => void = () => {};
  vi.mocked(api.calendarMonth).mockImplementation(async (m, id) =>
    id === "g"
      ? new Promise<CalendarMonth>((resolve) => { finish = resolve; })
      : { month: m, connections: [], events: [event({ title: "Quick" })], truncated: false });
  show();
  expect(within(await screen.findByRole("list", { name: "Events" })).getByText("Quick")).toBeVisible();
  expect(within(screen.getByRole("list", { name: "Accounts" })).getByText("loading…")).toBeVisible();
  finish({ month: MONTH, connections: [], events: [], truncated: false });
  await waitFor(() => expect(screen.queryByText("loading…")).toBeNull());
});

it("keeps the other accounts when one account's request fails", async () => {
  serve([outlook, google], { events: [event({ connection_id: "g", calendar_id: "cal-g", title: "Dentist" })] });
  const real = vi.mocked(api.calendarMonth).getMockImplementation()!;
  vi.mocked(api.calendarMonth).mockImplementation(async (m, id) => {
    if (id === "o") throw new ApiError(503, "store_unavailable");
    return real(m, id);
  });
  show();
  expect(within(await screen.findByRole("list", { name: "Events" })).getByText("Dentist")).toBeVisible();
  expect(await screen.findByText(/Work could not be loaded just now/)).toBeVisible();
});

it("drops a late answer for a month that is no longer shown", async () => {
  serve([outlook], {});
  let late: (m: CalendarMonth) => void = () => {};
  vi.mocked(api.calendarMonth).mockImplementation(async (m) =>
    m === MONTH
      ? new Promise<CalendarMonth>((resolve) => { late = resolve; })
      : { month: m, connections: [], events: [], truncated: false });
  show();
  await screen.findByRole("grid");
  fireEvent.click(screen.getByRole("button", { name: "Next month" }));
  await waitFor(() => expect(api.calendarMonth).toHaveBeenCalledTimes(2));
  late({ month: MONTH, connections: [], events: [event({ title: "Old month" })], truncated: false });
  expect(await screen.findByText(/No events in/)).toBeVisible();
  expect(screen.queryByText("Old month")).toBeNull();
});

it("colours each account differently, the same in the grid and in the account list", async () => {
  serve([outlook, google], {
    events: [
      event({}),
      event({ connection_id: "g", calendar_id: "cal-g", provider_event_id: "d", title: "Dentist", starts_at: at(14), ends_at: at(15) }),
    ],
  });
  show();
  await screen.findByRole("list", { name: "Events" });
  const chip = (title: string) =>
    [...document.querySelectorAll<HTMLElement>("[role=gridcell] [data-account]")].find((el) => el.textContent?.includes(title));
  const work = chip("Standup")?.dataset["account"];
  const gmail = chip("Dentist")?.dataset["account"];
  expect(work).toBeDefined();
  expect(gmail).toBeDefined();
  expect(work).not.toBe(gmail);
  const accounts = within(screen.getByRole("list", { name: "Accounts" }));
  expect(accounts.getByText("Work").closest("li")).toHaveAttribute("data-account", work);
  expect(accounts.getByText("Gmail").closest("li")).toHaveAttribute("data-account", gmail);
});

it("marks today in the grid for assistive technology", async () => {
  serve([outlook], { events: [event({})] });
  show();
  await screen.findByRole("list", { name: "Events" });
  const today = document.querySelector("[role=gridcell][aria-current=date]");
  expect(today).not.toBeNull();
  expect(today?.getAttribute("aria-label")).toContain(String(now.getDate()));
  expect(document.querySelectorAll("[aria-current=date]")).toHaveLength(1);
});
