import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { dayKey, monthKeyOf, shiftMonth } from "../../lib/calendar";
import { ipc } from "../../lib/ipc";
import type { CalendarAccount, CalendarMonth, MonthEvent } from "../../lib/types";
import { CalendarView } from "./CalendarView";

const now = new Date();
const thisMonth = monthKeyOf(now);
const account = (id: string): CalendarAccount => ({
  id, provider: "google", label: id, kind: "unknown", email: null, status: "connected",
  needs_sign_in: false, demo: false, last_fetch: null, last_ok_fetch: null,
});
const allDay = (title: string, connection: string, day = 15): MonthEvent => ({
  connection_id: connection, calendar_id: "k", provider_event_id: title, series_id: null, title,
  location: null, all_day: true, starts_at: null, ends_at: null,
  start_date: dayKey(new Date(now.getFullYear(), now.getMonth(), day)),
  end_date: dayKey(new Date(now.getFullYear(), now.getMonth(), day + 1)), time_zone: null,
});
const month = (m: string, events: MonthEvent[]): CalendarMonth => ({ month: m, connections: [], events, truncated: false });

function accounts(...ids: string[]) {
  vi.spyOn(ipc, "calendarAccounts").mockResolvedValue({ connections: ids.map(account) });
}

afterEach(() => vi.restoreAllMocks());

describe("CalendarView month grid", () => {
  it("shows every account's events on their day, from all accounts together", async () => {
    accounts("a1", "a2");
    vi.spyOn(ipc, "calendarMonth").mockImplementation((m, id) =>
      Promise.resolve(month(m, [allDay(id === "a1" ? "Dentist" : "Standup", id)])),
    );
    render(<CalendarView />);
    const cell = await screen.findByRole("gridcell", { name: /, 2 events$/ });
    expect(within(cell).getByText("Dentist")).toBeInTheDocument();
    expect(within(cell).getByText("Standup")).toBeInTheDocument();
  });

  it("shows event text as text, never as markup", async () => {
    accounts("a1");
    vi.spyOn(ipc, "calendarMonth").mockResolvedValue(month(thisMonth, [allDay("<img src=x onerror=alert(1)>", "a1")]));
    const { container } = render(<CalendarView />);
    expect(await screen.findAllByText("<img src=x onerror=alert(1)>")).not.toHaveLength(0);
    expect(container.querySelector("img")).toBeNull();
  });

  it("lists the selected day's events with their time", async () => {
    accounts("a1");
    vi.spyOn(ipc, "calendarMonth").mockResolvedValue(month(thisMonth, [allDay("Offsite", "a1", 15)]));
    render(<CalendarView />);
    fireEvent.click(await screen.findByRole("gridcell", { name: /, 1 event$/ }));
    const panel = screen.getByRole("complementary", { name: "Selected day" });
    expect(within(panel).getByText("Offsite")).toBeInTheDocument();
    expect(within(panel).getByText(/all day/)).toBeInTheDocument();
  });

  it("steps to the neighbouring months and asks for them", async () => {
    accounts("a1");
    const get = vi.spyOn(ipc, "calendarMonth").mockImplementation((m) => Promise.resolve(month(m, [])));
    render(<CalendarView />);
    fireEvent.click(await screen.findByRole("button", { name: "Next month" }));
    fireEvent.click(screen.getByRole("button", { name: "Previous month" }));
    fireEvent.click(screen.getByRole("button", { name: "Previous month" }));
    await waitFor(() => {
      const asked = get.mock.calls.map((c) => c[0]);
      expect(asked).toEqual(expect.arrayContaining([thisMonth, shiftMonth(thisMonth, 1), shiftMonth(thisMonth, -1)]));
    });
  });

  it("keeps one account's events when another fails, and says why in a code", async () => {
    accounts("good", "bad");
    vi.spyOn(ipc, "calendarMonth").mockImplementation((m, id) =>
      id === "bad" ? Promise.reject("unreachable") : Promise.resolve(month(m, [allDay("Kept", id)])),
    );
    render(<CalendarView />);
    expect(await screen.findByText("Kept")).toBeInTheDocument();
    expect(await screen.findByRole("alert")).toHaveTextContent("unreachable");
  });

  it("says when no account is connected", async () => {
    accounts();
    render(<CalendarView />);
    expect(await screen.findByText(/No calendar account is connected/)).toBeInTheDocument();
  });
});

describe("CalendarView year", () => {
  it("shows all twelve months, asks for each once, and opens the one you click", async () => {
    accounts("a1");
    const get = vi.spyOn(ipc, "calendarMonth").mockImplementation((m) => Promise.resolve(month(m, [])));
    render(<CalendarView />);
    await screen.findByRole("grid"); // the month view loaded first
    fireEvent.click(screen.getByRole("button", { name: "year" }));
    const year = String(now.getFullYear());
    expect(await screen.findAllByRole("button", { name: /^Open / })).toHaveLength(12);
    await waitFor(() => {
      const asked = get.mock.calls.map((c) => c[0]);
      expect(new Set(asked)).toEqual(new Set(Array.from({ length: 12 }, (_, i) => `${year}-${String(i + 1).padStart(2, "0")}`)));
      expect(asked.length).toBe(12); // this month was not asked twice
    });
    fireEvent.click(screen.getByRole("button", { name: /^Open December/ }));
    expect(await screen.findByRole("grid", { name: new RegExp(`December ${year}`) })).toBeInTheDocument();
  });
});
