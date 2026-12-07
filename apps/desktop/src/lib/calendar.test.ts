import { describe, expect, it } from "vitest";
import { byDay, dayKey, eventDays, monthGrid, shiftMonth, whenText, yearMonths } from "./calendar";
import type { MonthEvent } from "./types";

const event = (over: Partial<MonthEvent>): MonthEvent => ({
  connection_id: "c", calendar_id: "k", provider_event_id: "e", series_id: null, title: "T",
  location: null, all_day: false, starts_at: null, ends_at: null, start_date: null, end_date: null,
  time_zone: null, ...over,
});

describe("months", () => {
  it("steps across years", () => {
    expect(shiftMonth("2026-12", 1)).toBe("2027-01");
    expect(shiftMonth("2026-01", -1)).toBe("2025-12");
  });

  it("covers whole Monday-first weeks around the month", () => {
    const grid = monthGrid("2026-11"); // Nov 1 2026 is a Sunday
    expect(grid.length % 7).toBe(0);
    expect(dayKey(grid[0]!)).toBe("2026-10-26");
    expect(grid[0]!.getDay()).toBe(1);
    expect(grid.some((d) => dayKey(d) === "2026-11-30")).toBe(true);
    expect(grid[grid.length - 1]!.getDay()).toBe(0);
  });
});

describe("placing events", () => {
  it("keeps an all-day event on its calendar dates, end exclusive", () => {
    const trip = event({ all_day: true, start_date: "2026-11-20", end_date: "2026-11-23" });
    expect(eventDays(trip)).toEqual(["2026-11-20", "2026-11-21", "2026-11-22"]);
    expect(whenText(trip)).toContain("all day");
  });

  it("puts a timed event on each local day it touches, and not on the day it ends at midnight", () => {
    const start = new Date(2026, 10, 20, 22, 0);
    const late = event({ starts_at: start.toISOString(), ends_at: new Date(2026, 10, 21, 1, 0).toISOString() });
    expect(eventDays(late)).toEqual(["2026-11-20", "2026-11-21"]);
    const toMidnight = event({ starts_at: start.toISOString(), ends_at: new Date(2026, 10, 21, 0, 0).toISOString() });
    expect(eventDays(toMidnight)).toEqual(["2026-11-20"]);
    expect(whenText(late)).toMatch(/–/);
  });

  it("orders a day's events all-day first, then by start", () => {
    const morning = event({ provider_event_id: "m", starts_at: new Date(2026, 10, 20, 9).toISOString(), ends_at: new Date(2026, 10, 20, 10).toISOString() });
    const evening = event({ provider_event_id: "v", starts_at: new Date(2026, 10, 20, 18).toISOString(), ends_at: new Date(2026, 10, 20, 19).toISOString() });
    const allDay = event({ provider_event_id: "a", all_day: true, start_date: "2026-11-20", end_date: "2026-11-21" });
    const day = byDay([evening, morning, allDay]).get("2026-11-20")!;
    expect(day.map((e) => e.provider_event_id)).toEqual(["a", "m", "v"]);
  });
});

describe("a year", () => {
  it("lists its twelve months, January first, wherever you start", () => {
    const months = yearMonths("2026-07");
    expect([months.length, months[0], months[11]]).toEqual([12, "2026-01", "2026-12"]);
  });
});
