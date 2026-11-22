import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card, Notice } from "../components/ui/card";
import { Select } from "../components/ui/input";
import { ApiError, api } from "../lib/api";
import {
  byDay,
  chipTime,
  dayKey,
  eventKey,
  monthGrid,
  monthKeyOf,
  monthTitle,
  shiftMonth,
  whenText,
} from "../lib/calendar";
import {
  PROVIDER_NAME,
  STATUS_TEXT,
  checkedSignInUrl,
  safeHref,
  statusTone,
  whoText,
} from "../lib/integrations";
import { reasonText } from "../lib/reasons";
import type {
  CalendarConnection,
  CalendarMonth,
  CalendarSourceInfo,
  ConnectionMonth,
  MonthEvent,
} from "../lib/types";

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const CHIPS_PER_DAY = 3;
const REFRESH_MS = 120_000;

const detailOf = (e: unknown): string => (e instanceof ApiError ? e.detail : "unreachable");

/**
 * One month across every connected Outlook and Google account. Each month is fetched on the
 * server per account; an account that needs sign-in or whose provider is down says so and keeps
 * its last loaded events, while the others show normally. Every title, location and calendar
 * name is provider text and is rendered as text only.
 */
export function Calendar() {
  const navigate = useNavigate();
  const [month, setMonth] = useState(() => monthKeyOf(new Date()));
  const [connections, setConnections] = useState<CalendarConnection[]>();
  const [parts, setParts] = useState<Record<string, CalendarMonth>>({});
  const [loading, setLoading] = useState(true);
  const [problem, setProblem] = useState<string | null>(null);
  const [sources, setSources] = useState<Record<string, CalendarSourceInfo[]>>({});
  const [account, setAccount] = useState("");
  const [calendar, setCalendar] = useState("");
  const [selected, setSelected] = useState(() => dayKey(new Date()));
  const [refreshing, setRefreshing] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const shownMonth = useRef(month); // answers for any other month arrive late and are dropped

  /** Each account's month is its own request, shown as soon as it answers, so a slow or
   * failing account never holds up or hides another. */
  const load = useCallback(async (wanted: string) => {
    try {
      const listed = (await api.calendarConnections()).connections;
      if (shownMonth.current !== wanted) return null;
      setConnections(listed);
      setProblem(null);
      const ids = new Set(listed.map((c) => c.id)); // a removed account's month goes with it
      setParts((now) => Object.fromEntries(Object.entries(now).filter(([id]) => ids.has(id))));
      await Promise.all(listed.map(async (c) => {
        const part = await api.calendarMonth(wanted, c.id).catch((e: unknown) => failedPart(wanted, c.id, e));
        if (shownMonth.current === wanted) setParts((now) => ({ ...now, [c.id]: part }));
      }));
      return listed;
    } catch (e) {
      if (shownMonth.current === wanted) setProblem(detailOf(e));
      return null;
    } finally {
      if (shownMonth.current === wanted) setLoading(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    shownMonth.current = month;
    setLoading(true);
    setParts({});
    void load(month).then(async (listed) => {
      if (!active || !listed) return;
      const found = await Promise.all(listed.map(async (c) =>
        [c.id, (await api.calendarSources(c.id).catch(() => null))?.calendars ?? []] as const));
      if (active) setSources(Object.fromEntries(found));
    });
    const timer = window.setInterval(() => {
      if (!document.hidden) void load(month);
    }, REFRESH_MS);
    return () => { active = false; window.clearInterval(timer); };
  }, [month, load]);

  const view = useMemo<CalendarMonth | null>(() => {
    const loaded = Object.values(parts);
    if (loaded.length === 0) return null;
    return {
      month,
      connections: loaded.flatMap((p) => p.connections),
      events: loaded.flatMap((p) => p.events),
      truncated: loaded.some((p) => p.truncated),
    };
  }, [parts, month]);
  const byId = useMemo(() => new Map((connections ?? []).map((c) => [c.id, c])), [connections]);
  const states = useMemo(
    () => new Map((view?.connections ?? []).map((c) => [c.connection_id, c])),
    [view],
  );
  const calendarName = (event: MonthEvent) =>
    sources[event.connection_id]?.find((s) => s.id === event.calendar_id)?.name ?? "Calendar";
  const calendarChoices = (connections ?? [])
    .filter((c) => account === "" || c.id === account)
    .flatMap((c) => (sources[c.id] ?? []).filter((s) => s.enabled).map((s) => ({ connection: c, source: s })));

  const shown = (view?.events ?? []).filter((e) =>
    (account === "" || e.connection_id === account) && (calendar === "" || e.calendar_id === calendar));
  const days = byDay(shown);
  const grid = monthGrid(month);
  const today = dayKey(new Date());
  const dayEvents = days.get(selected) ?? [];
  const needsSignIn = (connections ?? []).filter((c) => c.needs_sign_in ||
    states.get(c.id)?.state === "needs_sign_in");
  const failing = (view?.connections ?? []).filter((c) => c.state === "failed");

  const go = (by: number) => {
    const next = shiftMonth(month, by);
    setMonth(next);
    setSelected(`${next}-01`);
  };

  async function refresh() {
    setRefreshing(true);
    setNote(null);
    try {
      const done = await api.refreshCalendarMonth(month, crypto.randomUUID());
      await load(done.month);
      const failed = done.connections.filter((c) => c.state === "failed" || c.state === "pending");
      if (failed.length > 0) {
        const names = failed.map((c) => byId.get(c.connection_id)?.label ?? "An account").join(", ");
        setNote(`${names}: not refreshed yet. Showing what was last loaded.`);
      }
    } catch (e) {
      setNote(reasonText(detailOf(e)));
    } finally {
      setRefreshing(false);
    }
  }

  async function reconnect(connection: CalendarConnection) {
    setNote(null);
    try {
      const started = await api.reconnectCalendar(connection.id);
      const url = checkedSignInUrl(connection.provider, started.authorization_url);
      if (url === null) throw new ApiError(0, "sign_in_start_failed");
      window.open(url, "_blank", "noopener");
      setNote(`Finish signing in to ${connection.label} in the new tab; this page refreshes on its own.`);
    } catch (e) {
      setNote(reasonText(detailOf(e)));
    }
  }

  async function prepare() {
    const [y, m, d] = selected.split("-").map(Number) as [number, number, number];
    const start = new Date(y, m - 1, d);
    const end = new Date(y, m - 1, d + 1);
    try {
      const run = await api.createRun("meeting-prep", {
        start: start.toISOString(),
        end: end.toISOString(),
        account_ids: account ? [account] : [],
        calendar_ids: calendar ? [calendar] : [],
      });
      navigate("/runs/" + run.id);
    } catch (e) {
      setNote(reasonText(detailOf(e)));
    }
  }

  const live = connections ?? [];
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="mr-auto text-lg font-semibold">Calendar</h1>
        <Button size="sm" variant="ghost" aria-label="Previous month" onClick={() => go(-1)}>‹</Button>
        <h2 className="min-w-40 text-center font-medium" aria-live="polite">{monthTitle(month)}</h2>
        <Button size="sm" variant="ghost" aria-label="Next month" onClick={() => go(1)}>›</Button>
        <Button size="sm" variant="ghost" onClick={() => { setMonth(monthKeyOf(new Date())); setSelected(today); }}>
          Today
        </Button>
        <Button size="sm" disabled={refreshing || live.length === 0} onClick={() => void refresh()}>
          {refreshing ? "Refreshing…" : "Refresh"}
        </Button>
      </div>

      {problem && <Notice tone="bad">{reasonText(problem)}</Notice>}
      {note && <Notice>{note}</Notice>}
      {loading && connections === undefined && <p role="status" className="text-muted">Loading calendar…</p>}

      {connections !== undefined && live.length === 0 && (
        <Card>
          <p>No calendar accounts are connected.</p>
          <p className="mt-1 text-muted">
            Connect an Outlook or Google account in{" "}
            <Link className="underline" to="/integrations">Integrations</Link>; its events appear here.
          </p>
        </Card>
      )}

      {needsSignIn.map((connection) => (
        <Notice key={connection.id} tone="warn">
          <span>
            {connection.label} ({whoText(connection)}) needs you to sign in again. Its last loaded events
            stay; other accounts are unaffected.{" "}
          </span>
          <Button size="sm" variant="primary" onClick={() => void reconnect(connection)}>
            Reconnect {connection.label}
          </Button>
        </Notice>
      ))}
      {failing.map((state) => {
        const connection = byId.get(state.connection_id);
        return connection && !connection.needs_sign_in ? (
          <Notice key={state.connection_id} tone="warn">
            {connection.label} could not be loaded just now ({failText(state)}). Showing what was last loaded.
          </Notice>
        ) : null;
      })}

      {live.length > 0 && (
        <>
          <div className="flex flex-wrap items-end gap-3 text-sm">
            <label className="grid gap-1">
              Account
              <Select value={account} onChange={(e) => { setAccount(e.target.value); setCalendar(""); }}>
                <option value="">All accounts</option>
                {live.map((c) => <option key={c.id} value={c.id}>{c.label} — {whoText(c)}</option>)}
              </Select>
            </label>
            <label className="grid gap-1">
              Calendar
              <Select value={calendar} onChange={(e) => setCalendar(e.target.value)}>
                <option value="">All calendars</option>
                {calendarChoices.map(({ connection, source }) => (
                  <option key={source.id} value={source.id}>{source.name} — {connection.label}</option>
                ))}
              </Select>
            </label>
            <ul className="flex flex-wrap gap-2" aria-label="Accounts">
              {live.map((c) => (
                <li key={c.id} className="flex items-center gap-1 rounded-md border border-border px-2 py-1">
                  <span className="font-medium">{c.label}</span>
                  <span className="text-muted">{PROVIDER_NAME[c.provider]}</span>
                  <Badge tone={statusTone(c.status)}>{STATUS_TEXT[c.status]}</Badge>
                  {parts[c.id] === undefined && <span className="text-muted">loading…</span>}
                  {states.get(c.id)?.state === "pending" && <span className="text-muted">still loading…</span>}
                </li>
              ))}
            </ul>
          </div>

          {view === null && !problem && <p role="status" className="text-muted">Loading {monthTitle(month)}…</p>}
          {(view?.connections ?? []).filter((c) => c.truncated).map((c) => (
            <Notice key={c.connection_id} tone="warn">
              {byId.get(c.connection_id)?.label ?? "An account"} has more events this month than can be shown at once.
            </Notice>
          ))}

          <div role="grid" aria-label={monthTitle(month)} className="grid grid-cols-7 overflow-hidden rounded-md border border-border text-sm">
            {WEEKDAYS.map((name) => (
              <div key={name} role="columnheader" className="border-b border-border bg-panel-2 px-2 py-1 text-xs text-muted">{name}</div>
            ))}
            {grid.map((day) => {
              const key = dayKey(day);
              const list = days.get(key) ?? [];
              const inMonth = key.startsWith(month);
              return (
                <button
                  key={key}
                  type="button"
                  role="gridcell"
                  aria-selected={key === selected}
                  aria-label={`${day.toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" })}, ${list.length} event${list.length === 1 ? "" : "s"}`}
                  onClick={() => setSelected(key)}
                  className={[
                    "flex min-h-20 flex-col items-stretch gap-0.5 border-b border-r border-border p-1 text-left align-top",
                    inMonth ? "" : "text-muted",
                    key === selected ? "bg-panel-2" : "hover:bg-panel",
                  ].join(" ")}
                >
                  <span className={key === today ? "self-start rounded-full bg-accent px-1.5 text-accent-text" : "self-start px-1.5"}>
                    {day.getDate()}
                  </span>
                  {list.slice(0, CHIPS_PER_DAY).map((event) => (
                    <span key={eventKey(event)} className="truncate rounded border border-border px-1 text-xs">
                      {chipTime(event) && <span className="text-muted">{chipTime(event)} </span>}
                      {event.title || "Untitled event"}
                    </span>
                  ))}
                  {list.length > CHIPS_PER_DAY && (
                    <span className="text-xs text-muted">+{list.length - CHIPS_PER_DAY} more</span>
                  )}
                </button>
              );
            })}
          </div>

          <section aria-label="Selected day" className="flex flex-col gap-2">
            <div className="flex items-center gap-2">
              <h2 className="mr-auto font-medium">
                {new Date(`${selected}T00:00:00`).toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" })}
              </h2>
              <Button size="sm" disabled={dayEvents.length === 0} onClick={() => void prepare()}>Prepare</Button>
            </div>
            {view !== null && shown.length === 0 && (
              <p className="text-muted">No events in {monthTitle(month)} for the selected accounts and calendars.</p>
            )}
            {view !== null && shown.length > 0 && dayEvents.length === 0 && (
              <p className="text-muted">Nothing on this day.</p>
            )}
            {dayEvents.length > 0 && (
              <ul className="grid gap-2" aria-label="Events">
                {dayEvents.map((event) => {
                  const connection = byId.get(event.connection_id);
                  const join = safeHref(event.meeting_link);
                  const open = safeHref(event.web_link);
                  return (
                    <li key={eventKey(event)}>
                      <Card>
                        <p className="font-medium">{event.title || "Untitled event"}</p>
                        <p>{whenText(event)}</p>
                        {event.location && <p className="text-muted">{event.location}</p>}
                        <div className="mt-1 flex flex-wrap items-center gap-2 text-sm">
                          {join && (
                            <a className="underline" href={join} target="_blank" rel="noopener noreferrer">Join meeting</a>
                          )}
                          {open && (
                            <a className="text-muted underline" href={open} target="_blank" rel="noopener noreferrer">
                              Open in {connection ? PROVIDER_NAME[connection.provider] : "calendar"}
                            </a>
                          )}
                        </div>
                        <p className="mt-1 text-xs text-muted">
                          {connection ? `${connection.label} · ${whoText(connection)}` : "Unknown account"} · {calendarName(event)}
                        </p>
                      </Card>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>
        </>
      )}
    </div>
  );
}

function failText(state: ConnectionMonth): string {
  if (state.outcome === "rate_limited") return "the provider asked to slow down";
  if (state.outcome === "unavailable") return "the provider did not answer";
  return "an error";
}

/** An account whose month request failed: its own failed state, not a failed page. */
function failedPart(month: string, connectionId: string, e: unknown): CalendarMonth {
  const outcome = e instanceof ApiError ? e.detail : "unreachable";
  return {
    month,
    connections: [{ connection_id: connectionId, state: "failed", outcome, retry_after_seconds: null, loaded_at: null, truncated: false }],
    events: [],
    truncated: false,
  };
}
