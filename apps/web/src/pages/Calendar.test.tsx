import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "../lib/api";
import type { CalendarAccount, CalendarEvents, Run } from "../lib/types";
import { Calendar } from "./Calendar";

const hostile = '<img src=x onerror="alert(1)">';
const account = (id: string, label: string, status: CalendarAccount["status"] = "connected"): CalendarAccount => ({
  id, label, status, provider: "fake", demo: true, tenant_kind: "work",
  last_sync: null, last_ok_sync: null,
});
const events = (id: string): CalendarEvents => ({
  truncated: false,
  events: [{
    account_id: id, calendar_id: "shared", provider_event_id: "same", series_id: null,
    subject: hostile, location: null, all_day: true, starts_at: null, ends_at: null,
    start_date: "2026-11-18", end_date: "2026-11-19", time_zone: null, source_link: null, demo: true,
  }],
});
function show(accounts: CalendarAccount[]) {
  vi.spyOn(api, "calendarAccounts").mockResolvedValue({ accounts, demo_accounts_enabled: true });
  return render(
    <MemoryRouter>
      <Routes>
        <Route index element={<Calendar />} />
        <Route path="/runs/test-run" element={<h1>Run report</h1>} />
      </Routes>
    </MemoryRouter>,
  );
}
afterEach(() => vi.restoreAllMocks());

it("offers setup without requesting events for disconnected accounts", async () => {
  const fetchEvents = vi.spyOn(api, "calendarEvents");
  show([account("a", "Work", "disconnected")]);
  expect(await screen.findByRole("link", { name: "Integrations" })).toBeVisible();
  expect(fetchEvents).not.toHaveBeenCalled();
});

it("shows duplicate meetings with separate demo badges, renders text, and prepares the selected account", async () => {
  vi.spyOn(api, "calendarEvents").mockImplementation(async (_start, _end, id) => events(id));
  const create = vi.spyOn(api, "createRun").mockResolvedValue({ id: "test-run" } as Run);
  const { container } = show([account("a", "Work", "stale"), account("b", "Home")]);
  const list = await screen.findByRole("list", { name: "Upcoming events" });
  expect(within(list).getAllByText(hostile)).toHaveLength(2);
  expect(within(list).getAllByText("Demo")).toHaveLength(2);
  expect(within(list).getByText("Work")).toBeVisible();
  expect(within(list).getByText("Home")).toBeVisible();
  expect(container.querySelector("img")).toBeNull();
  expect(screen.getByText("Stale")).toBeVisible();
  expect(screen.getAllByText("Never synced")).toHaveLength(2);
  fireEvent.change(screen.getByRole("combobox", { name: "Account" }), { target: { value: "b" } });
  expect(within(list).queryByText("Work")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Prepare" }));
  expect(await screen.findByRole("heading", { name: "Run report" })).toBeVisible();
  expect(create).toHaveBeenCalledWith("meeting-prep", expect.objectContaining({ account_ids: ["b"] }));
});

it("keeps other accounts visible after an event request fails", async () => {
  vi.spyOn(api, "calendarEvents").mockImplementation(async (_start, _end, id) => {
    if (id === "a") throw new Error("unreachable");
    return events(id);
  });
  show([account("a", "Work"), account("b", "Home")]);
  expect(await screen.findByText("Could not load events for this account.")).toBeVisible();
  expect(await screen.findByText(hostile)).toBeVisible();
});
