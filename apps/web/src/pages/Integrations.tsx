import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card, CardTitle, Notice } from "../components/ui/card";
import { Input, Select } from "../components/ui/input";
import { ApiError, api } from "../lib/api";
import {
  FAST_POLL_MS,
  SETUP_ADDRESSES,
  SLOW_POLL_MS,
  STATUS_TEXT,
  attemptText,
  checkedSignInUrl,
  loadedText,
  statusHint,
  statusTone,
  whoText,
} from "../lib/integrations";
import { reasonText } from "../lib/reasons";
import type {
  CalendarConnection,
  CalendarProviders,
  CalendarSources,
  ProviderInfo,
  SignInKind,
} from "../lib/types";
import { usePoll } from "../lib/usePoll";

const detailOf = (e: unknown): string =>
  e instanceof ApiError ? (e.status === 429 ? "rate limit exceeded" : e.detail) : "unreachable";

type SignInProvider = "outlook" | "google";

/**
 * Calendar accounts: connect Outlook (Microsoft 365, Outlook.com) and Google (Gmail, Workspace)
 * accounts in any combination, reconnect or disconnect each one on its own. A sign-in opens the
 * provider's page in a new tab; only Microsoft's and Google's own sign-in hosts are ever opened.
 * Labels, emails and calendar names are rendered as text only.
 */
export function Integrations() {
  const [ms, setMs] = useState(SLOW_POLL_MS);
  const providers = usePoll(() => api.calendarProviders(), ms);
  const connections = usePoll(() => api.calendarConnections(), ms);

  const waiting = providers.data?.attempts.some((a) => a.status === "pending") ?? false;
  const wasWaiting = useRef(false);
  useEffect(() => {
    setMs(waiting ? FAST_POLL_MS : SLOW_POLL_MS);
    if (wasWaiting.current && !waiting) connections.reload();
    wasWaiting.current = waiting;
    // Runs only when `waiting` changes: `connections.reload` is a new function on every render.
  }, [waiting]);

  const reload = () => {
    providers.reload();
    connections.reload();
  };
  const error = providers.error ?? connections.error;
  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-3xl">Integrations</h1>
      <p className="text-muted">
        Calendar accounts SIVART can read. Read-only: SIVART never changes a calendar. Their events
        appear together on the <Link className="underline" to="/calendar">Calendar</Link> page.
      </p>
      {error && <Notice tone={providers.data ? "warn" : "bad"}>{reasonText(error.detail)}</Notice>}
      {providers.loading && connections.loading && <p role="status" className="text-muted">Loading…</p>}
      {connections.data && (
        <Connections connections={connections.data.connections} reload={reload} />
      )}
      {providers.data && (
        <Connect providers={providers.data} connections={connections.data?.connections ?? []} reload={reload} />
      )}
      {providers.data && <Attempts providers={providers.data} />}
      {providers.data?.demo_enabled && <Demo reload={reload} />}
    </div>
  );
}

// --- connected accounts ---------------------------------------------------------------------------

function Connections({ connections, reload }: { connections: CalendarConnection[]; reload: () => void }) {
  return (
    <Card aria-label="Connected accounts">
      <CardTitle>Connected accounts</CardTitle>
      {connections.length === 0 ? (
        <p className="text-muted">No calendar accounts yet. Connect one below.</p>
      ) : (
        <ul className="grid gap-3">
          {connections.map((c) => <ConnectionRow key={c.id} connection={c} reload={reload} />)}
        </ul>
      )}
    </Card>
  );
}

function ConnectionRow({ connection, reload }: { connection: CalendarConnection; reload: () => void }) {
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [calendars, setCalendars] = useState<
    null | { state: "loading" } | { state: "error"; reason: string } | { state: "ready"; list: CalendarSources }
  >(null);
  const canReconnect = connection.provider === "outlook" || connection.provider === "google";

  const reconnect = async () => {
    setBusy(true);
    setNote(null);
    try {
      const started = await api.reconnectCalendar(connection.id);
      const url = checkedSignInUrl(connection.provider, started.authorization_url);
      if (url === null) {
        setNote(reasonText("sign_in_start_failed"));
        return;
      }
      window.open(url, "_blank", "noopener");
      setNote("Finish signing in in the new tab. Choose the same account to reconnect it.");
      reload();
    } catch (e) {
      setNote(reasonText(detailOf(e)));
    } finally {
      setBusy(false);
    }
  };

  const disconnect = async () => {
    setBusy(true);
    try {
      await api.disconnectCalendar(connection.id);
    } catch (e) {
      setNote(reasonText(detailOf(e)));
    } finally {
      setBusy(false);
      setConfirming(false);
      reload();
    }
  };

  const loadCalendars = async () => {
    setCalendars({ state: "loading" });
    try {
      setCalendars({ state: "ready", list: await api.calendarSources(connection.id) });
    } catch (e) {
      setCalendars({ state: "error", reason: detailOf(e) });
    }
  };

  const toggle = async (calendarId: string, enabled: boolean) => {
    try {
      const done = await api.setCalendarEnabled(connection.id, calendarId, enabled);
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

  const hint = statusHint(connection.status);
  return (
    <li aria-label={`Account ${connection.label}`} className="rounded-lg border border-border bg-panel-2/40 p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{connection.label}</span>
        <span className="text-muted">{whoText(connection)}</span>
        {connection.kind !== "unknown" && <span className="text-muted">({connection.kind})</span>}
        {connection.demo && <Badge tone="accent">Demo</Badge>}
        <Badge className="ml-auto" tone={statusTone(connection.status)}>{STATUS_TEXT[connection.status]}</Badge>
      </div>
      {hint && <p className="mt-1 text-muted">{hint}</p>}
      <p className="mt-1 text-muted">{loadedText(connection)}</p>
      {note && <p role="status" className="mt-1">{note}</p>}
      <div className="mt-2 flex flex-wrap items-center gap-2">
        {canReconnect && (
          <Button size="sm" variant={connection.needs_sign_in ? "primary" : "secondary"} disabled={busy}
            onClick={() => void reconnect()}>
            Reconnect
          </Button>
        )}
        <Button size="sm" variant="ghost" aria-expanded={calendars !== null}
          onClick={() => (calendars === null ? void loadCalendars() : setCalendars(null))}>
          Calendars
        </Button>
        {confirming ? (
          <span className="ml-auto flex items-center gap-2">
            <span>Disconnect {connection.label}? Its tokens are deleted; other accounts are unaffected.</span>
            <Button size="sm" variant="danger" disabled={busy} onClick={() => void disconnect()}>Yes, disconnect</Button>
            <Button size="sm" variant="ghost" onClick={() => setConfirming(false)}>Keep</Button>
          </span>
        ) : (
          <Button className="ml-auto" size="sm" variant="ghost" onClick={() => setConfirming(true)}>Disconnect</Button>
        )}
      </div>
      {calendars !== null && (
        <div className="mt-2 border-t border-border pt-2">
          {calendars.state === "loading" && <p className="text-muted">Loading calendars…</p>}
          {calendars.state === "error" && <p className="text-warn">Could not load calendars: {reasonText(calendars.reason)}</p>}
          {calendars.state === "ready" && !calendars.list.loaded && (
            <p className="text-muted">Calendars are listed after the first month loads (open the Calendar page).</p>
          )}
          {calendars.state === "ready" && (
            <ul className="grid gap-1">
              {calendars.list.calendars.map((c) => (
                <li key={c.id} className="flex items-center gap-2">
                  <Button size="sm" variant="secondary" role="switch" aria-checked={c.enabled}
                    aria-label={`Show calendar ${c.name}`} onClick={() => void toggle(c.id, !c.enabled)}>
                    {c.enabled ? "On" : "Off"}
                  </Button>
                  <span>{c.name}</span>
                  {c.is_default && <span className="text-muted">(default)</span>}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </li>
  );
}

// --- connecting -----------------------------------------------------------------------------------

function Connect({
  providers,
  connections,
  reload,
}: {
  providers: CalendarProviders;
  connections: CalendarConnection[];
  reload: () => void;
}) {
  const count = (provider: SignInProvider) => connections.filter((c) => c.provider === provider).length;
  return (
    <div className="grid gap-4 md:grid-cols-2">
      <ConnectCard provider="outlook" title="Connect Outlook account" info={providers.outlook} reload={reload}
        existing={count("outlook")}
        blurb="Microsoft 365 work or school accounts and personal Outlook.com, Hotmail or Live accounts." />
      <ConnectCard provider="google" title="Connect Google account" info={providers.google} reload={reload}
        existing={count("google")}
        blurb="Gmail and Google Workspace accounts. Invitations on the account's calendar appear too." />
    </div>
  );
}

/** A value to copy into the provider's page, with a button that copies it. */
function CopyValue({ label, value }: { label: string; value: string }) {
  const [copied, setCopied] = useState(false);
  const copy = () => {
    void navigator.clipboard?.writeText(value)?.then(() => setCopied(true)).catch(() => undefined);
  };
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <code className="break-all rounded bg-panel-2/70 px-1.5 py-0.5 text-xs">{value}</code>
      <Button size="sm" variant="ghost" aria-label={`Copy ${label}`} onClick={copy}>
        {copied ? "Copied" : "Copy"}
      </Button>
    </span>
  );
}

/**
 * Not set up yet: what to do at the provider (once), then paste what it gives back. The pasted
 * values go to the API and nowhere else; they are never shown again and never kept in the page
 * after a successful save.
 */
function SetupGuide({ provider, info, reload }: { provider: SignInProvider; info: ProviderInfo; reload: () => void }) {
  const [clientId, setClientId] = useState("");
  const [secret, setSecret] = useState("");
  const [tenant, setTenant] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const google = provider === "google";

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    setProblem(null);
    setPending(true);
    try {
      await api.saveCalendarCredentials(
        provider,
        google
          ? { client_id: clientId.trim(), client_secret: secret.trim() }
          : tenant.trim() === ""
            ? { client_id: clientId.trim() }
            : { client_id: clientId.trim(), tenant: tenant.trim() },
      );
      setClientId("");
      setSecret("");
      setTenant("");
      reload();
    } catch (err) {
      setProblem(detailOf(err));
    } finally {
      setPending(false);
    }
  };

  return (
    <div className="grid gap-3 text-sm">
      <p>One-time setup (about two minutes). SIVART never sees your calendar password.</p>
      {google ? (
        <ol className="list-decimal space-y-1 pl-5">
          <li>
            In your browser, open the Google Calendar API page and click Enable:{" "}
            <CopyValue label="Google Calendar API address" value={SETUP_ADDRESSES.googleCalendarApi} />
          </li>
          <li>
            Then open Google Cloud Credentials, choose Create credentials, then OAuth client ID, then Desktop app. If
            asked, set the audience to External and add your own Google address as a test user:{" "}
            <CopyValue label="Google Cloud Credentials address" value={SETUP_ADDRESSES.googleCredentials} />
          </li>
          <li>Copy the Client ID and the Client secret it shows, and paste them below.</li>
        </ol>
      ) : (
        <ol className="list-decimal space-y-1 pl-5">
          <li>
            In your browser, open Microsoft Entra, then App registrations, then New registration:{" "}
            <CopyValue label="Microsoft Entra address" value={SETUP_ADDRESSES.entra} />
          </li>
          <li>
            Supported account types: accounts in any organizational directory and personal Microsoft accounts (or one organization only: then also paste the Directory ID below). Platform:
            Mobile and desktop applications, with this redirect address:{" "}
            {info.redirect_uri &&<CopyValue label="redirect address" value={info.redirect_uri} />}
          </li>
          <li>
            Open API permissions, add Microsoft Graph, Delegated, <code className="text-xs">Calendars.ReadBasic</code>.
          </li>
          <li>Copy the Application (client) ID from the Overview page and paste it below.</li>
        </ol>
      )}
      <form onSubmit={(e) => void save(e)} className="grid gap-2">
        <label className="grid gap-1">
          {google ? "Client ID" : "Application (client) ID"}
          <Input value={clientId} maxLength={200} autoComplete="off" spellCheck={false}
            onChange={(e) => setClientId(e.target.value)} />
        </label>
        {google && (
          <label className="grid gap-1">
            Client secret
            <Input type="password" value={secret} maxLength={200} autoComplete="off" spellCheck={false}
              onChange={(e) => setSecret(e.target.value)} />
          </label>
        )}
        {!google && (
          <details className="text-muted">
            <summary className="cursor-pointer">App registered for one organization only?</summary>
            <label className="mt-2 grid gap-1">
              Directory (tenant) ID, from the same Overview page
              <Input value={tenant} maxLength={64} autoComplete="off" spellCheck={false}
                onChange={(e) => setTenant(e.target.value)} />
            </label>
          </details>
        )}
        <Button type="submit" variant="primary"
          disabled={pending || clientId.trim() === "" || (google && secret.trim() === "")}>
          Save and continue
        </Button>
      </form>
      {problem && <Notice tone="bad">{reasonText(problem)}</Notice>}
      <details className="text-muted">
        <summary className="cursor-pointer">Prefer to use .env?</summary>
        <ol className="mt-2 list-decimal space-y-1 pl-5">
          {info.steps.map((step, i) => <li key={i}>{step}</li>)}
        </ol>
      </details>
    </div>
  );
}

/** Shown under the connect form once the provider is on: where the app's ids came from. */
function SavedNote({ provider, info, reload }: { provider: SignInProvider; info: ProviderInfo; reload: () => void }) {
  const [confirming, setConfirming] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  if (info.source === "env") return <p className="text-xs text-muted">Set in .env.</p>;
  if (info.source !== "saved") return null;
  const remove = async () => {
    setProblem(null);
    try {
      await api.removeCalendarCredentials(provider);
      reload();
    } catch (err) {
      setProblem(detailOf(err));
    } finally {
      setConfirming(false);
    }
  };
  return (
    <div className="mt-2 border-t border-border pt-2 text-xs text-muted">
      <span>
        Sign-in app saved on this computer
        {info.credentials === "encrypted" ? " (encrypted)." : " (kept in memory only: enter it again after a restart)."}
      </span>{" "}
      {confirming ? (
        <span className="inline-flex flex-wrap items-center gap-2">
          <span>Remove it? You can paste it again later.</span>
          <Button size="sm" variant="danger" onClick={() => void remove()}>Yes, remove</Button>
          <Button size="sm" variant="ghost" onClick={() => setConfirming(false)}>Keep</Button>
        </span>
      ) : (
        <Button size="sm" variant="ghost" onClick={() => setConfirming(true)}>Remove</Button>
      )}
      {problem && <div className="mt-1"><Notice tone="bad">{reasonText(problem)}</Notice></div>}
    </div>
  );
}

function ConnectCard({
  provider,
  title,
  blurb,
  info,
  existing,
  reload,
}: {
  provider: SignInProvider;
  title: string;
  blurb: string;
  info: ProviderInfo;
  existing: number;
  reload: () => void;
}) {
  const [label, setLabel] = useState("");
  const [hint, setHint] = useState("");
  const [kind, setKind] = useState<SignInKind>("work");
  const [address, setAddress] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const name = provider === "outlook" ? "Outlook" : "Google";
  const suggestion = existing === 0 ? name : `${name} ${existing + 1}`;

  const start = async (e: React.FormEvent) => {
    e.preventDefault();
    setProblem(null);
    setAddress(null);
    setPending(true);
    try {
      const started = await api.connectCalendar(provider, {
        label: label.trim() || suggestion,
        login_hint: hint.trim() || null,
        ...(provider === "outlook" ? { kind } : {}),
      });
      const url = checkedSignInUrl(provider, started.authorization_url);
      if (url === null) {
        setProblem("sign_in_start_failed");
        return;
      }
      setAddress(url);
      window.open(url, "_blank", "noopener");
      reload();
    } catch (err) {
      setProblem(detailOf(err));
    } finally {
      setPending(false);
    }
  };

  return (
    <Card aria-label={title}>
      <CardTitle>{title}</CardTitle>
      <p className="mb-2 text-sm text-muted">{blurb}</p>
      {!info.configured ? (
        <SetupGuide provider={provider} info={info} reload={reload} />
      ) : !info.sign_in_available ? (
        <Notice tone="warn">Sign-in is unavailable: the return address could not be opened ({info.listener}).</Notice>
      ) : (
        <form onSubmit={(e) => void start(e)} className="grid gap-2 text-sm">
          <label className="grid gap-1">
            Name for this account
            <Input value={label} maxLength={80} onChange={(e) => setLabel(e.target.value)} placeholder={suggestion} />
          </label>
          <details className="rounded-lg border border-border px-3 py-2">
            <summary className="cursor-pointer text-muted">Options</summary>
            <div className="mt-2 grid gap-2">
              <label className="grid gap-1">
                Email (optional, preselects the account)
                <Input type="email" value={hint} maxLength={254} onChange={(e) => setHint(e.target.value)} />
              </label>
              {provider === "outlook" && (
                <label className="grid gap-1">
                  Account type
                  <Select value={kind} onChange={(e) => setKind(e.target.value as SignInKind)}>
                    <option value="work">Work</option>
                    <option value="school">School</option>
                  </Select>
                </label>
              )}
            </div>
          </details>
          <Button type="submit" variant="primary" disabled={pending}>{title}</Button>
          <p className="text-muted">
            The account chooser always appears, so you can pick a different account or add a second one.
          </p>
          {info.tokens === "memory_only" || info.tokens === "encryption_unavailable" ? (
            <p className="text-warn">Tokens are kept in memory only on this computer: sign in again after a restart.</p>
          ) : null}
        </form>
      )}
      {info.configured && <SavedNote provider={provider} info={info} reload={reload} />}
      {address !== null && (
        <p className="mt-2 break-all text-sm">
          A sign-in tab was opened. If it did not open, <a className="underline" href={address} target="_blank" rel="noopener noreferrer">continue here</a>.
        </p>
      )}
      {problem && <div className="mt-2"><Notice tone="bad">{reasonText(problem)}</Notice></div>}
    </Card>
  );
}

function Attempts({ providers }: { providers: CalendarProviders }) {
  const recent = providers.attempts.slice(0, 5);
  if (recent.length === 0) return null;
  return (
    <Card aria-label="Recent sign-ins">
      <CardTitle>Recent sign-ins</CardTitle>
      <ul className="grid gap-1 text-sm">
        {recent.map((a) => (
          <li key={a.attempt_id} role={a.status === "pending" ? "status" : undefined}>
            {a.label} ({a.provider === "outlook" ? "Outlook" : "Google"}): {attemptText(a.status)}
          </li>
        ))}
      </ul>
    </Card>
  );
}

function Demo({ reload }: { reload: () => void }) {
  const [label, setLabel] = useState("Sample calendar");
  const [problem, setProblem] = useState<string | null>(null);
  const add = async (e: React.FormEvent) => {
    e.preventDefault();
    setProblem(null);
    try {
      await api.createDemoConnection(label.trim(), crypto.randomUUID());
      reload();
    } catch (err) {
      setProblem(detailOf(err));
    }
  };
  return (
    <Card aria-label="Sample data">
      <CardTitle>Sample data</CardTitle>
      <form onSubmit={(e) => void add(e)} className="flex flex-wrap items-end gap-2 text-sm">
        <label className="grid gap-1">
          Demo account name
          <Input value={label} maxLength={80} onChange={(e) => setLabel(e.target.value)} className="w-56" />
        </label>
        <Button type="submit" disabled={label.trim() === ""}>Add demo account</Button>
        <span className="text-muted">Sample events, not a real calendar.</span>
      </form>
      {problem && <div className="mt-2"><Notice tone="bad">{reasonText(problem)}</Notice></div>}
    </Card>
  );
}
