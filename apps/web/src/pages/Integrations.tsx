import { GoogleCalendarSetup } from "./GoogleCalendarSetup";
import { useEffect, useRef, useState } from "react";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card, CardTitle, Notice } from "../components/ui/card";
import { ApiError, api } from "../lib/api";
import {
  API_RATE_LIMIT_SECONDS,
  FAST_POLL_MS,
  SLOW_POLL_MS,
  STATUS_TEXT,
  attemptText,
  cooldownFor,
  isMicrosoftSignInUrl,
  reportText,
  statusHint,
  statusTone,
  syncLines,
} from "../lib/integrations";
import { reasonText } from "../lib/reasons";
import type {
  CalendarAccount,
  CalendarList,
  OutlookStatus,
  SignInKind,
} from "../lib/types";
import { usePoll } from "../lib/usePoll";

const detailOf = (e: unknown): string => (e instanceof ApiError ? (e.status === 429 ? "rate limit exceeded" : e.detail) : "unreachable");
const newKey = (): string => crypto.randomUUID();

/**
 * Calendar accounts. Adding a Microsoft account opens Microsoft's sign-in in a new tab, which is
 * the one place this app opens an address it did not build: only Microsoft's own host is allowed.
 * Every label and calendar name comes from outside and is only ever rendered as text.
 */
export function Integrations() {
  const [ms, setMs] = useState(SLOW_POLL_MS);
  const status = usePoll(() => api.outlookStatus(), ms);
  const accounts = usePoll(() => api.calendarAccounts(), SLOW_POLL_MS);

  // Ask faster while a sign-in waits in the browser, and refresh the accounts when it ends.
  const waiting = status.data?.attempts.some((a) => a.status === "pending") ?? false;
  const wasWaiting = useRef(false);
  useEffect(() => {
    setMs(waiting ? FAST_POLL_MS : SLOW_POLL_MS);
    if (wasWaiting.current && !waiting) accounts.reload();
    wasWaiting.current = waiting;
    // Runs only when `waiting` changes: `accounts.reload` is a new function on every render.
  }, [waiting]);

  const error = status.error ?? accounts.error;
  const stale = error !== null && (status.data !== null || accounts.data !== null);
  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-lg font-semibold">Integrations</h1>
      <GoogleCalendarSetup />
      <p className="text-muted">Calendar accounts SIVART can read. Read-only: SIVART never changes a calendar.</p>
      {error && !stale && <Notice tone="bad">{reasonText(error.detail)}</Notice>}
      {stale && error && (
        <Notice tone="warn">
          Stale: the last refresh failed ({reasonText(error.detail)}). Showing earlier data.
        </Notice>
      )}
      {status.loading && accounts.loading && <p className="text-muted">Loading…</p>}
      {status.data && <Setup status={status.data} />}
      {accounts.data && (
        <Accounts accounts={accounts.data.accounts} reload={() => accounts.reload()} />
      )}
      {status.data && (
        <AddAccount
          status={status.data}
          demoEnabled={accounts.data?.demo_accounts_enabled === true}
          reload={() => {
            status.reload();
            accounts.reload();
          }}
        />
      )}
    </div>
  );
}

function Setup({ status }: { status: OutlookStatus }) {
  return (
    <Card aria-label="Outlook setup">
      <CardTitle>Outlook</CardTitle>
      {status.configured ? (
        <ul className="grid gap-1 text-sm">
          <li>Sign-in is set up.</li>
          <li>
            Sign-in return address:{" "}
            {status.listener.running ? "listening" : `not listening (${status.listener.reason})`}
          </li>
          <li>
            Token cache:{" "}
            {status.cache_persisted === true
              ? "encrypted on this computer"
              : status.cache_persisted === false
                ? "memory only (sign in again after a restart)"
                : "unknown"}
          </li>
        </ul>
      ) : (
        <div className="text-sm">
          <p>Outlook sign-in is not set up yet. To set it up:</p>
          <ol className="mt-2 list-decimal space-y-1 pl-5">
            {status.steps.map((step, i) => (
              <li key={i}>{step}</li>
            ))}
          </ol>
        </div>
      )}
    </Card>
  );
}

function Accounts({ accounts, reload }: { accounts: CalendarAccount[]; reload: () => void }) {
  return (
    <Card aria-label="Accounts">
      <CardTitle>Accounts</CardTitle>
      {accounts.length === 0 ? (
        <p className="text-muted">No calendar accounts yet.</p>
      ) : (
        <ul className="grid gap-3">
          {accounts.map((a) => (
            <AccountRow key={a.id} account={a} reload={reload} />
          ))}
        </ul>
      )}
    </Card>
  );
}

function AccountRow({ account, reload }: { account: CalendarAccount; reload: () => void }) {
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [coolUntil, setCoolUntil] = useState(0);
  const [now, setNow] = useState(() => Date.now());
  const [confirming, setConfirming] = useState(false);
  const [calendars, setCalendars] = useState<
    null | { state: "loading" } | { state: "error"; reason: string } | { state: "ready"; list: CalendarList }
  >(null);
  const cooling = now < coolUntil;

  useEffect(() => {
    if (coolUntil === 0 || Date.now() >= coolUntil) return;
    const timer = window.setTimeout(() => setNow(Date.now()), coolUntil - Date.now() + 50);
    return () => window.clearTimeout(timer);
  }, [coolUntil]);

  const pause = (seconds: number) => {
    setNow(Date.now());
    setCoolUntil(Date.now() + seconds * 1000);
  };

  const loadCalendars = async () => {
    setCalendars({ state: "loading" });
    try {
      setCalendars({ state: "ready", list: await api.calendarList(account.id) });
    } catch (e) {
      setCalendars({ state: "error", reason: detailOf(e) });
    }
  };

  const sync = async () => {
    if (busy) return;
    setBusy(true);
    try {
      // A new key for every press: the same press retried is safe, a new press is a new sync.
      const report = await api.syncAccount(account.id, newKey());
      setNote(reportText(report));
      const wait = cooldownFor(report);
      if (wait > 0) pause(wait);
      if (calendars !== null) void loadCalendars();
    } catch (e) {
      const reason = detailOf(e);
      setNote(reasonText(reason));
      if (reason === "rate limit exceeded") pause(API_RATE_LIMIT_SECONDS);
    } finally {
      setBusy(false);
      reload();
    }
  };

  const remove = async () => {
    setBusy(true);
    try {
      await api.removeAccount(account.id);
    } catch (e) {
      setNote(reasonText(detailOf(e)));
    } finally {
      setBusy(false);
      setConfirming(false);
      reload();
    }
  };

  const toggle = async (calendarId: string, enabled: boolean) => {
    try {
      const done = await api.setCalendarEnabled(account.id, calendarId, enabled);
      setCalendars((current) =>
        current?.state === "ready"
          ? {
              state: "ready",
              list: {
                ...current.list,
                calendars: current.list.calendars.map((c) => (c.id === done.id ? { ...c, enabled: done.enabled } : c)),
              },
            }
          : current,
      );
    } catch (e) {
      setNote(reasonText(detailOf(e)));
    }
  };

  const hint = statusHint(account.status);
  return (
    <li aria-label={`Account ${account.label}`} className="rounded-md border border-border p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{account.label}</span>
        {account.demo && <Badge tone="accent">Demo</Badge>}
        {account.tenant_kind !== "unknown" && <span className="text-muted">{account.tenant_kind}</span>}
        <Badge className="ml-auto" tone={statusTone(account.status)}>
          {STATUS_TEXT[account.status]}
        </Badge>
      </div>
      {hint && <p className="mt-1 text-muted">{hint}</p>}
      <div className="mt-1 text-muted">
        {syncLines(account).map((line) => (
          <div key={line}>{line}</div>
        ))}
      </div>
      {note && (
        <p role="status" className="mt-1">
          {note}
        </p>
      )}
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <Button size="sm" disabled={busy || cooling} onClick={() => void sync()}>
          {busy ? "Syncing…" : cooling ? "Wait to sync again" : "Sync now"}
        </Button>
        <Button
          size="sm"
          variant="ghost"
          aria-expanded={calendars !== null}
          onClick={() => (calendars === null ? void loadCalendars() : setCalendars(null))}
        >
          Calendars
        </Button>
        {confirming ? (
          <span className="ml-auto flex items-center gap-2">
            <span>Remove this account?</span>
            <Button size="sm" variant="danger" disabled={busy} onClick={() => void remove()}>
              Yes, remove
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setConfirming(false)}>
              Keep
            </Button>
          </span>
        ) : (
          <Button className="ml-auto" size="sm" variant="ghost" onClick={() => setConfirming(true)}>
            Remove
          </Button>
        )}
      </div>
      {calendars !== null && (
        <div className="mt-2 border-t border-border pt-2">
          {calendars.state === "loading" && <p className="text-muted">Loading calendars…</p>}
          {calendars.state === "error" && (
            <p className="text-warn">Could not load calendars: {reasonText(calendars.reason)}</p>
          )}
          {calendars.state === "ready" && !calendars.list.synced && (
            <p className="text-muted">Calendars appear after the first sync.</p>
          )}
          {calendars.state === "ready" && calendars.list.synced && calendars.list.calendars.length === 0 && (
            <p className="text-muted">This account has no calendars.</p>
          )}
          {calendars.state === "ready" && (
            <ul className="grid gap-1">
              {calendars.list.calendars.map((c) => (
                <li key={c.id} className="flex items-center gap-2">
                  <Button
                    size="sm"
                    variant="secondary"
                    role="switch"
                    aria-checked={c.enabled}
                    aria-label={`Show calendar ${c.name}`}
                    onClick={() => void toggle(c.id, !c.enabled)}
                  >
                    {c.enabled ? "On" : "Off"}
                  </Button>
                  <span>{c.name}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </li>
  );
}

function AddAccount({
  status,
  demoEnabled,
  reload,
}: {
  status: OutlookStatus;
  demoEnabled: boolean;
  reload: () => void;
}) {
  const [label, setLabel] = useState("");
  const [kind, setKind] = useState<SignInKind>("work");
  const [demoLabel, setDemoLabel] = useState("Demo calendar");
  const [problem, setProblem] = useState<string | null>(null);
  const [address, setAddress] = useState<string | null>(null);
  const [copied, setCopied] = useState<"yes" | "no" | null>(null);

  const start = async (e: React.FormEvent) => {
    e.preventDefault();
    setProblem(null);
    setAddress(null);
    setCopied(null);
    try {
      const started = await api.startSignIn(label.trim(), kind);
      // Only Microsoft's own sign-in host is ever opened; anything else is refused, never followed.
      if (!isMicrosoftSignInUrl(started.authorization_url)) {
        setProblem("sign_in_start_failed");
        return;
      }
      setAddress(started.authorization_url);
      window.open(started.authorization_url, "_blank", "noopener");
      reload();
    } catch (err) {
      setProblem(detailOf(err));
    }
  };

  const copy = async () => {
    if (address === null) return;
    try {
      await navigator.clipboard.writeText(address);
      setCopied("yes");
    } catch {
      setCopied("no");
    }
  };

  const addDemo = async (e: React.FormEvent) => {
    e.preventDefault();
    setProblem(null);
    try {
      await api.createDemoAccount(demoLabel.trim(), newKey());
      reload();
    } catch (err) {
      setProblem(detailOf(err));
    }
  };

  const pending = status.attempts.filter((a) => a.status === "pending");
  const finished = status.attempts.filter((a) => a.status !== "pending").slice(0, 3);
  return (
    <Card aria-label="Add an account">
      <CardTitle>Add an account</CardTitle>
      {status.configured ? (
        <form onSubmit={(e) => void start(e)} className="flex flex-wrap items-end gap-2 text-sm">
          <label className="grid gap-1">
            Account name
            <input
              value={label}
              maxLength={80}
              onChange={(e) => setLabel(e.target.value)}
              className="h-9 w-56 rounded-md border border-border bg-panel-2 px-2"
            />
          </label>
          <label className="grid gap-1">
            Account type
            <select
              value={kind}
              onChange={(e) => setKind(e.target.value as SignInKind)}
              className="h-9 rounded-md border border-border bg-panel-2 px-2"
            >
              <option value="work">Work</option>
              <option value="school">School</option>
            </select>
          </label>
          <Button type="submit" variant="primary" disabled={label.trim() === ""}>
            Sign in with Microsoft
          </Button>
        </form>
      ) : (
        <p className="text-sm text-muted">Set up Outlook sign-in first (see the steps above).</p>
      )}
      {address !== null && (
        <div className="mt-3 text-sm">
          <p>A Microsoft sign-in tab was opened. If it did not open, copy this address into your browser:</p>
          <div className="mt-1 flex flex-wrap items-center gap-2">
            <code className="break-all rounded border border-border px-1.5 py-0.5">{address}</code>
            <Button size="sm" onClick={() => void copy()}>
              Copy
            </Button>
            {copied === "yes" && <span role="status">Copied</span>}
            {copied === "no" && <span role="status">Could not copy: select the address instead.</span>}
          </div>
        </div>
      )}
      {pending.length > 0 && (
        <p role="status" className="mt-3 text-sm">
          {pending.map((a) => `${a.label}: ${attemptText(a.status)}`).join("; ")}
        </p>
      )}
      {finished.length > 0 && (
        <ul className="mt-3 grid gap-1 text-sm text-muted" aria-label="Recent sign-ins">
          {finished.map((a) => (
            <li key={a.attempt_id}>
              {a.label}: {attemptText(a.status)}
            </li>
          ))}
        </ul>
      )}
      {problem && (
        <div className="mt-3">
          <Notice tone="bad">{reasonText(problem)}</Notice>
        </div>
      )}
      {demoEnabled && (
        <form onSubmit={(e) => void addDemo(e)} className="mt-4 flex flex-wrap items-end gap-2 border-t border-border pt-3 text-sm">
          <label className="grid gap-1">
            Demo account name
            <input
              value={demoLabel}
              maxLength={80}
              onChange={(e) => setDemoLabel(e.target.value)}
              className="h-9 w-56 rounded-md border border-border bg-panel-2 px-2"
            />
          </label>
          <Button type="submit" disabled={demoLabel.trim() === ""}>
            Add demo account
          </Button>
          <span className="text-muted">Sample data, not a real calendar.</span>
        </form>
      )}
    </Card>
  );
}
