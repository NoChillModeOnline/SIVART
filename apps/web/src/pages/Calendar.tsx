import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card, Notice } from "../components/ui/card";
import { api } from "../lib/api";
import { STATUS_TEXT, statusTone, syncLines } from "../lib/integrations";
import type { CalendarAccount, CalendarEvents } from "../lib/types";

const DAY_MS = 86_400_000;

export function Calendar() {
  const navigate = useNavigate();
  const [range] = useState(() => {
    const now = new Date();
    now.setUTCHours(0, 0, 0, 0);
    return { start: now.toISOString(), end: new Date(+now + 14 * DAY_MS).toISOString() };
  });
  const [accounts, setAccounts] = useState<CalendarAccount[]>();
  const [results, setResults] = useState<Record<string, CalendarEvents | null>>({});
  const [selected, setSelected] = useState("");
  const [loadFailed, setLoadFailed] = useState(false);
  const [preparing, setPreparing] = useState(false);
  const [prepareFailed, setPrepareFailed] = useState(false);

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;

    async function refresh() {
      try {
        const { accounts: loaded } = await api.calendarAccounts();
        if (!active) return;
        setLoadFailed(false);
        setAccounts(loaded);
        const connected = loaded.filter((account) => account.status !== "disconnected");
        await Promise.all(connected.map(async (account) => {
          const result = await api.calendarEvents(range.start, range.end, account.id).catch(() => null);
          if (active) setResults((previous) => ({ ...previous, [account.id]: result }));
        }));
      } catch {
        if (active) setLoadFailed(true);
      } finally {
        if (active) timer = setTimeout(() => void refresh(), 60_000);
      }
    }
    void refresh();
    return () => { active = false; clearTimeout(timer); };
  }, [range]);

  const visible = accounts?.filter((account) => account.status !== "disconnected" &&
    (selected === "" || selected === account.id)) ?? [];
  const events = visible.flatMap((account) =>
    (results[account.id]?.events ?? []).map((event) => ({ account, event })),
  ).sort((left, right) =>
    (left.event.starts_at ?? left.event.start_date ?? "").localeCompare(
      right.event.starts_at ?? right.event.start_date ?? "",
    ),
  );

  async function prepare() {
    setPreparing(true);
    setPrepareFailed(false);
    try {
      const run = await api.createRun("meeting-prep", {
        ...range, account_ids: visible.map((account) => account.id),
      });
      navigate("/runs/" + run.id);
    } catch {
      setPrepareFailed(true);
    } finally {
      setPreparing(false);
    }
  }

  return (
    <div className="space-y-4">
      <h1 className="text-lg font-semibold">Calendar</h1>
      {loadFailed && <Notice tone="bad">Could not load calendar accounts.</Notice>}
      {!loadFailed && accounts === undefined && <p role="status">Loading calendars…</p>}
      {accounts?.every((account) => account.status === "disconnected") && (
        <p>Connect a calendar account in <Link className="underline" to="/integrations">Integrations</Link>, then sync it to see events.</p>
      )}
      {accounts?.some((account) => account.status !== "disconnected") && (
        <>
          <p>Upcoming 14 days (UTC)</p>
          <div className="flex flex-wrap items-center gap-3">
            <label>
              Account{" "}
              <select className="rounded border bg-transparent p-1" value={selected} onChange={(event) => setSelected(event.target.value)}>
                <option value="">All accounts</option>
                {accounts.filter((account) => account.status !== "disconnected").map((account) => (
                  <option key={account.id} value={account.id}>{account.label}</option>
                ))}
              </select>
            </label>
            <Button disabled={preparing || events.length === 0} onClick={() => void prepare()}>
              {preparing ? "Preparing…" : "Prepare"}
            </Button>
          </div>
          {prepareFailed && <Notice tone="bad">Could not start meeting prep.</Notice>}
          {visible.map((account) => (
            <Card key={account.id}>
              <h2 className="font-medium">{account.label} <Badge tone={statusTone(account.status)}>{STATUS_TEXT[account.status]}</Badge></h2>
              {account.status !== "stale" && account.last_ok_sync &&
                Date.now() - Date.parse(account.last_ok_sync.finished_at) > DAY_MS && <Badge tone="warn">Stale</Badge>}
              {syncLines(account).map((line) => <p key={line}>{line}</p>)}
              {results[account.id] === undefined && <p role="status">Loading events…</p>}
              {results[account.id] === null && <Notice tone="bad">Could not load events for this account.</Notice>}
              {results[account.id]?.truncated && <Notice tone="warn">Only the first 500 events are shown for this account.</Notice>}
            </Card>
          ))}
          {events.length > 0 && (
            <ul className="space-y-2" aria-label="Upcoming events">
              {events.map(({ account, event }) => (
                <li key={JSON.stringify([account.id, event.calendar_id, event.provider_event_id])}>
                  <Card>
                    <p className="font-medium">{event.subject || "Untitled event"}</p>
                    <p>{event.starts_at ? new Date(event.starts_at).toLocaleString() : event.start_date + " (all day)"}</p>
                    {event.location && <p>{event.location}</p>}
                    <Badge>{account.label}</Badge>{" "}
                    {event.demo && <Badge>Demo</Badge>}
                  </Card>
                </li>
              ))}
            </ul>
          )}
          {events.length === 0 && visible.every((account) => results[account.id] != null) && <p>No events in this window.</p>}
        </>
      )}
    </div>
  );
}
