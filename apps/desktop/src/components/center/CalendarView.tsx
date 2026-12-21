import { ChevronLeft, ChevronRight, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { byDay, chipTime, dayKey, eventKey, monthGrid, monthKeyOf, monthTitle, shiftMonth, whenText, yearMonths } from "../../lib/calendar";
import { ipc } from "../../lib/ipc";
import { reasonText } from "../../lib/reasons";
import type { MonthEvent } from "../../lib/types";
import { cn } from "../../lib/utils";

/** One month across every connected account. `problems` are reason codes, one per account that failed. */
interface Loaded {
  events: MonthEvent[];
  problems: string[];
  accounts: number;
}

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const MAX_CHIPS = 3;

/** Each account's month is its own request, so a slow or failing account never hides another's. */
async function loadMonth(month: string): Promise<Loaded> {
  const accounts = (await ipc.calendarAccounts()).connections;
  const parts = await Promise.all(
    accounts.map((a) =>
      ipc.calendarMonth(month, a.id).then(
        (m) => ({ events: m.events, problem: null as string | null }),
        (e: unknown) => ({ events: [] as MonthEvent[], problem: typeof e === "string" ? e : "unknown" }),
      ),
    ),
  );
  return {
    events: parts.flatMap((p) => p.events),
    problems: [...new Set(parts.flatMap((p) => (p.problem === null ? [] : [p.problem])))],
    accounts: accounts.length,
  };
}

/** The main calendar: a month grid with a day panel, or all twelve months of a year at a glance. */
export function CalendarView() {
  const [month, setMonth] = useState(() => monthKeyOf(new Date()));
  const [mode, setMode] = useState<"month" | "year">("month");
  const [selected, setSelected] = useState(() => dayKey(new Date()));
  const [loaded, setLoaded] = useState<Record<string, Loaded>>({});
  const [busy, setBusy] = useState(false);
  const asked = useRef(new Set<string>()); // months already requested, so a re-render never repeats one

  const fetchMonth = useCallback(async (key: string) => {
    const result = await loadMonth(key).catch(
      (e: unknown): Loaded => ({ events: [], problems: [typeof e === "string" ? e : "unknown"], accounts: 0 }),
    );
    setLoaded((now) => ({ ...now, [key]: result }));
  }, []);

  const year = month.slice(0, 4);
  const watch = mode === "month" ? month : year; // stepping months inside one year asks for nothing new
  // Month view needs one month; year view needs twelve, fetched one after another so the server is not flooded.
  useEffect(() => {
    let live = true;
    const wanted = mode === "month" ? [month] : yearMonths(month);
    void (async () => {
      for (const key of wanted) {
        if (!live) return;
        if (asked.current.has(key)) continue;
        asked.current.add(key);
        await fetchMonth(key);
      }
    })();
    return () => {
      live = false;
    };
  }, [mode, watch, fetchMonth]);

  async function reload() {
    setBusy(true);
    const keys = mode === "month" ? [month] : yearMonths(month);
    for (const key of keys) await fetchMonth(key);
    setBusy(false);
  }

  const here = loaded[month];
  const days = useMemo(() => byDay(here?.events ?? []), [here]);
  const today = dayKey(new Date());
  const step = mode === "month" ? 1 : 12;

  return (
    <div className="flex h-full min-h-0 flex-col gap-2 p-3">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <button aria-label={mode === "month" ? "Previous month" : "Previous year"} className="rounded border border-line p-1" onClick={() => setMonth(shiftMonth(month, -step))}>
          <ChevronLeft size={16} />
        </button>
        <h2 className="min-w-40 text-center text-base font-medium">{mode === "month" ? monthTitle(month) : year}</h2>
        <button aria-label={mode === "month" ? "Next month" : "Next year"} className="rounded border border-line p-1" onClick={() => setMonth(shiftMonth(month, step))}>
          <ChevronRight size={16} />
        </button>
        <button className="rounded border border-line px-2 py-1 text-xs" onClick={() => { setMonth(monthKeyOf(new Date())); setSelected(today); }}>
          Today
        </button>
        <div role="group" aria-label="View" className="ml-2 flex overflow-hidden rounded border border-line text-xs">
          {(["month", "year"] as const).map((m) => (
            <button key={m} aria-pressed={mode === m} onClick={() => setMode(m)} className={cn("px-2 py-1 capitalize", mode === m && "bg-zinc-800 text-zinc-100")}>
              {m}
            </button>
          ))}
        </div>
        <button className="ml-auto flex items-center gap-1 rounded border border-line px-2 py-1 text-xs" disabled={busy} onClick={() => void reload()}>
          <RefreshCw size={12} className={cn(busy && "animate-spin")} /> Reload
        </button>
      </div>

      {mode === "month" && here?.problems.map((p) => (
        <p key={p} role="alert" className="text-xs text-worker">{reasonText(p)}</p>
      ))}
      {mode === "month" && here?.accounts === 0 && (
        <p className="text-xs text-zinc-400">No calendar account is connected. Connect one from the Integrations button.</p>
      )}

      {mode === "month" ? (
        <div className="grid min-h-0 flex-1 gap-3 lg:grid-cols-[minmax(0,1fr)_16rem]">
          <div role="grid" aria-label={monthTitle(month)} className="grid min-h-0 grid-cols-7 overflow-auto rounded border border-line text-xs" style={{ gridTemplateRows: `auto repeat(${monthGrid(month).length / 7}, minmax(5.5rem, 1fr))` }}>
            {WEEKDAYS.map((d) => (
              <div key={d} role="columnheader" className="border-b border-line bg-canvas px-1 py-0.5 text-zinc-400">
                {d}
              </div>
            ))}
            {monthGrid(month).map((day) => {
              const key = dayKey(day);
              const list = days.get(key) ?? [];
              const inMonth = monthKeyOf(day) === month;
              return (
                <button
                  key={key}
                  role="gridcell"
                  aria-selected={key === selected}
                  aria-label={`${day.toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" })}, ${list.length} event${list.length === 1 ? "" : "s"}`}
                  onClick={() => setSelected(key)}
                  className={cn(
                    "flex min-w-0 flex-col items-stretch gap-0.5 overflow-hidden border-b border-r border-line p-1 text-left hover:bg-zinc-800/60",
                    !inMonth && "opacity-40",
                    key === selected && "bg-zinc-800/80",
                  )}
                >
                  <span className={cn("self-start rounded-full px-1.5 font-mono", key === today && "bg-scanner text-canvas")}>{day.getDate()}</span>
                  {list.slice(0, MAX_CHIPS).map((e) => (
                    <span key={eventKey(e)} className="truncate rounded bg-zinc-800 px-1">
                      {chipTime(e) !== "" && <span className="mr-1 text-zinc-400">{chipTime(e)}</span>}
                      {e.title}
                    </span>
                  ))}
                  {list.length > MAX_CHIPS && <span className="px-1 text-zinc-400">+{list.length - MAX_CHIPS} more</span>}
                </button>
              );
            })}
          </div>
          <aside aria-label="Selected day" className="min-h-0 overflow-auto rounded border border-line p-2 text-xs">
            <h3 className="mb-2 text-sm font-medium">
              {new Date(`${selected}T00:00:00`).toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" })}
            </h3>
            {(days.get(selected) ?? []).length === 0 && <p className="text-zinc-400">Nothing scheduled.</p>}
            <ul className="space-y-2">
              {(days.get(selected) ?? []).map((e) => (
                <li key={eventKey(e)} className="rounded bg-zinc-800/60 p-2">
                  <p className="break-words font-medium">{e.title}</p>
                  <p className="text-zinc-400">{whenText(e)}</p>
                  {e.location !== null && e.location !== "" && <p className="break-words text-zinc-400">{e.location}</p>}
                </li>
              ))}
            </ul>
          </aside>
        </div>
      ) : (
        <div className="grid min-h-0 flex-1 grid-cols-2 gap-3 overflow-auto md:grid-cols-3 xl:grid-cols-4">
          {yearMonths(month).map((key) => (
            <YearMonth
              key={key}
              month={key}
              data={loaded[key]}
              current={key === monthKeyOf(new Date())}
              onOpen={() => { setMonth(key); setMode("month"); }}
            />
          ))}
        </div>
      )}
    </div>
  );
}

/** A small month: one dot-shaded cell per day, and how many events it holds. Opens the month on click. */
function YearMonth({ month, data, current, onOpen }: { month: string; data: Loaded | undefined; current: boolean; onOpen: () => void }) {
  const days = useMemo(() => byDay(data?.events ?? []), [data]);
  const count = data?.events.length;
  return (
    <button
      aria-label={`Open ${monthTitle(month)}${count === undefined ? "" : `, ${count} event${count === 1 ? "" : "s"}`}`}
      onClick={onOpen}
      className={cn("flex flex-col gap-1 rounded border border-line p-2 text-left hover:bg-zinc-800/60", current && "border-scanner")}
    >
      <span className="flex items-baseline justify-between text-xs">
        <span className="font-medium">{monthTitle(month).replace(/\s*\d{4}$/, "")}</span>
        <span className="text-zinc-400">{count === undefined ? "…" : data?.problems.length ? "!" : count}</span>
      </span>
      <span className="grid grid-cols-7 gap-px text-center font-mono text-[10px]" aria-hidden>
        {monthGrid(month).map((day) => {
          const n = days.get(dayKey(day))?.length ?? 0;
          return (
            <span key={dayKey(day)} className={cn(monthKeyOf(day) !== month && "opacity-0", n > 0 && "rounded bg-scanner/40 text-zinc-100", n === 0 && "text-zinc-500")}>
              {day.getDate()}
            </span>
          );
        })}
      </span>
    </button>
  );
}
