import type { MonthEvent } from "./types";

/** A calendar month as "YYYY-MM". */
export type MonthKey = string;

const pad = (n: number) => String(n).padStart(2, "0");

export function monthKeyOf(date: Date): MonthKey {
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}`;
}

export function shiftMonth(month: MonthKey, by: number): MonthKey {
  const [year, index] = month.split("-").map(Number) as [number, number];
  return monthKeyOf(new Date(year, index - 1 + by, 1));
}

export function monthTitle(month: MonthKey): string {
  const [year, index] = month.split("-").map(Number) as [number, number];
  return new Date(year, index - 1, 1).toLocaleDateString(undefined, { month: "long", year: "numeric" });
}

/** A local calendar day as "YYYY-MM-DD". */
export function dayKey(date: Date): string {
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

/** The days a month grid shows: whole weeks (Monday first) covering the month, in local time. */
export function monthGrid(month: MonthKey): Date[] {
  const [year, index] = month.split("-").map(Number) as [number, number];
  const first = new Date(year, index - 1, 1);
  const lead = (first.getDay() + 6) % 7; // days before the 1st since Monday
  const start = new Date(year, index - 1, 1 - lead);
  const last = new Date(year, index, 0);
  const trail = 6 - ((last.getDay() + 6) % 7);
  const count = lead + last.getDate() + trail;
  return Array.from({ length: count }, (_, i) =>
    new Date(start.getFullYear(), start.getMonth(), start.getDate() + i));
}

/** The local days an event covers. All-day events keep their calendar dates (end exclusive);
 * timed events cover each local day they touch. */
export function eventDays(event: MonthEvent): string[] {
  if (event.all_day && event.start_date && event.end_date) {
    const days: string[] = [];
    const [y, m, d] = event.start_date.split("-").map(Number) as [number, number, number];
    for (let day = new Date(y, m - 1, d); dayKey(day) < event.end_date && days.length < 62;
      day = new Date(day.getFullYear(), day.getMonth(), day.getDate() + 1)) {
      days.push(dayKey(day));
    }
    return days;
  }
  if (!event.starts_at || !event.ends_at) return [];
  const start = new Date(event.starts_at);
  const end = new Date(event.ends_at);
  const days: string[] = [];
  const last = end > start ? new Date(+end - 1) : start; // an event ending at midnight ends the day before
  for (let day = new Date(start.getFullYear(), start.getMonth(), start.getDate());
    day <= last && days.length < 62;
    day = new Date(day.getFullYear(), day.getMonth(), day.getDate() + 1)) {
    days.push(dayKey(day));
  }
  return days;
}

/** Events by local day, each day's events in start order (all-day first). */
export function byDay(events: MonthEvent[]): Map<string, MonthEvent[]> {
  const days = new Map<string, MonthEvent[]>();
  for (const event of events) {
    for (const day of eventDays(event)) {
      const list = days.get(day) ?? [];
      list.push(event);
      days.set(day, list);
    }
  }
  for (const list of days.values()) list.sort(compareEvents);
  return days;
}

export function compareEvents(left: MonthEvent, right: MonthEvent): number {
  if (left.all_day !== right.all_day) return left.all_day ? -1 : 1;
  const a = left.starts_at ?? left.start_date ?? "";
  const b = right.starts_at ?? right.start_date ?? "";
  return a.localeCompare(b) || left.title.localeCompare(right.title);
}

function dateText(isoDate: string): string {
  const [y, m, d] = isoDate.split("-").map(Number) as [number, number, number];
  return new Date(y, m - 1, d).toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
}

const time = (d: Date) => d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });

/** Start and end in the viewer's time zone, or the dates of an all-day event. */
export function whenText(event: MonthEvent): string {
  if (event.all_day && event.start_date && event.end_date) {
    const days = eventDays(event);
    const last = days[days.length - 1] ?? event.start_date;
    return last === event.start_date
      ? `${dateText(event.start_date)} · all day`
      : `${dateText(event.start_date)} – ${dateText(last)} · all day`;
  }
  if (!event.starts_at || !event.ends_at) return "";
  const start = new Date(event.starts_at);
  const end = new Date(event.ends_at);
  const day = start.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
  return start.toDateString() === end.toDateString()
    ? `${day}, ${time(start)} – ${time(end)}`
    : `${day}, ${time(start)} – ${end.toLocaleDateString(undefined, { month: "short", day: "numeric" })}, ${time(end)}`;
}

/** The short label in a grid cell: the start time, or nothing for all-day. */
export function chipTime(event: MonthEvent): string {
  return event.all_day || !event.starts_at ? "" : time(new Date(event.starts_at));
}

export function eventKey(event: MonthEvent): string {
  return JSON.stringify([event.connection_id, event.calendar_id, event.provider_event_id]);
}

/** The twelve months of `month`'s year, January first. */
export function yearMonths(month: MonthKey): MonthKey[] {
  const year = month.slice(0, 4);
  return Array.from({ length: 12 }, (_, i) => `${year}-${pad(i + 1)}`);
}
