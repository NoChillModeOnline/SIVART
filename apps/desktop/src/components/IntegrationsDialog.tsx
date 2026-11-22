import * as Dialog from "@radix-ui/react-dialog";
import { useEffect, useState } from "react";
import {
  REFRESH_MS,
  STATUS_TEXT,
  loadedLine,
  statusHint,
  webAddress,
  whoText,
} from "../lib/integrations";
import { reasonText } from "../lib/reasons";
import type { CalendarAccount, ProviderInfo } from "../lib/types";
import { useIntegrationsStore } from "../store/useIntegrationsStore";

/**
 * Calendar accounts: which Outlook and Google accounts are connected, when they last loaded, and
 * what the owner can do. Every label, email and calendar name is text from outside, so it is only
 * ever rendered as a text node. Connecting or reconnecting needs a browser, so it lives in the web
 * app; this window never opens a provider's address.
 */
export function IntegrationsDialog() {
  const open = useIntegrationsStore((s) => s.open);
  const setOpen = useIntegrationsStore((s) => s.setOpen);
  const refresh = useIntegrationsStore((s) => s.refresh);
  const loadAddress = useIntegrationsStore((s) => s.loadAddress);
  const status = useIntegrationsStore((s) => s.status);
  const accounts = useIntegrationsStore((s) => s.accounts);
  const error = useIntegrationsStore((s) => s.error);

  // Ask only while the screen is open: two reads now, then two every few seconds.
  useEffect(() => {
    if (!open) return;
    void refresh();
    void loadAddress();
    const timer = window.setInterval(() => void refresh(), REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [open, refresh, loadAddress]);

  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[1000] backdrop-blur-[3px] bg-black/70" />
        <Dialog.Content className="pop-in fixed z-[1001] top-1/2 left-1/2 flex max-h-[85vh] w-[40rem] max-w-[94vw] -translate-x-1/2 -translate-y-1/2 flex-col rounded-lg border border-line bg-pane p-4 shadow-2xl">
          <Dialog.Title className="text-sm font-semibold">Integrations</Dialog.Title>
          <Dialog.Description className="mt-1 text-xs text-zinc-400">
            Calendar accounts SIVART can read. Read-only: SIVART never changes a calendar.
          </Dialog.Description>
          <div className="mt-3 min-h-0 flex-1 space-y-4 overflow-auto pr-1">
            {error !== null && (
              <p role="alert" className="rounded border border-amber-500/40 bg-amber-500/10 p-2 text-xs text-amber-300">
                {accounts === null && status === null
                  ? `Could not load integrations: ${reasonText(error)}`
                  : `Not refreshed: ${reasonText(error)}. What is shown may be out of date.`}
              </p>
            )}
            {accounts === null && status === null && error === null && (
              <p role="status" className="text-xs text-zinc-400">Loading…</p>
            )}
            {status !== null && <SetupSection />}
            {accounts !== null && <AccountsSection stale={error !== null} />}
            {accounts !== null && <AddSection />}
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

function ProviderLine({ name, info }: { name: string; info: ProviderInfo }) {
  return (
    <div className="mt-1 text-xs text-zinc-300">
      <p>
        {name}:{" "}
        {!info.configured
          ? "not set up"
          : info.sign_in_available
            ? "ready to connect from the web app"
            : `sign-in unavailable (${info.listener})`}
        {info.tokens === "memory_only" || info.tokens === "encryption_unavailable"
          ? " · tokens in memory only (sign in again after a restart)"
          : info.tokens === "encrypted"
            ? " · tokens encrypted on this computer"
            : ""}
      </p>
      {!info.configured && info.steps.length > 0 && (
        <ol className="mt-1 list-decimal space-y-1 pl-5">
          {info.steps.map((step, i) => <li key={i}>{step}</li>)}
        </ol>
      )}
    </div>
  );
}

function SetupSection() {
  const status = useIntegrationsStore((s) => s.status);
  if (status === null) return null;
  return (
    <section aria-label="Calendar setup">
      <h3 className="text-xs font-semibold uppercase tracking-wide text-zinc-400">Providers</h3>
      <ProviderLine name="Outlook" info={status.outlook} />
      <ProviderLine name="Google" info={status.google} />
      {status.attempts.some((a) => a.status === "pending") && (
        <p className="mt-1 text-xs text-zinc-300">A sign-in is waiting in the browser.</p>
      )}
    </section>
  );
}

function AccountsSection({ stale }: { stale: boolean }) {
  const accounts = useIntegrationsStore((s) => s.accounts);
  if (accounts === null) return null;
  return (
    <section aria-label="Accounts">
      <h3 className="text-xs font-semibold uppercase tracking-wide text-zinc-400">
        Accounts{stale && <span className="ml-2 normal-case text-amber-300">(may be out of date)</span>}
      </h3>
      {accounts.connections.length === 0 ? (
        <p className="mt-1 text-xs text-zinc-400">No calendar accounts yet.</p>
      ) : (
        <ul className="mt-1 space-y-2">
          {accounts.connections.map((a) => (
            <AccountRow key={a.id} account={a} />
          ))}
        </ul>
      )}
    </section>
  );
}

function AccountRow({ account }: { account: CalendarAccount }) {
  const note = useIntegrationsStore((s) => s.notes[account.id]);
  const busy = useIntegrationsStore((s) => s.busy[account.id] === true);
  const coolUntil = useIntegrationsStore((s) => s.coolUntil[account.id]);
  const calendars = useIntegrationsStore((s) => s.calendars[account.id]);
  const { sync, remove, loadCalendars, toggleCalendar } = useIntegrationsStore.getState();
  const [confirming, setConfirming] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const cooling = coolUntil !== undefined && now < coolUntil;

  // Re-enable the button when its pause ends; no timer runs when there is no pause.
  useEffect(() => {
    if (coolUntil === undefined || Date.now() >= coolUntil) return;
    const timer = window.setTimeout(() => setNow(Date.now()), coolUntil - Date.now() + 50);
    return () => window.clearTimeout(timer);
  }, [coolUntil]);

  const hint = statusHint(account.status);
  return (
    <li className="rounded border border-line bg-canvas p-2 text-xs" aria-label={`Account ${account.label}`}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-zinc-100">{account.label}</span>
        {account.demo && (
          <span className="rounded border border-scanner/50 px-1 text-xs uppercase text-scanner">Demo</span>
        )}
        <span className="text-zinc-400">{whoText(account)}</span>
        <span className="ml-auto rounded bg-zinc-800 px-1.5 py-0.5">{STATUS_TEXT[account.status]}</span>
      </div>
      {hint !== null && <p className="mt-1 text-zinc-400">{hint}</p>}
      <div className="mt-1 text-zinc-400">{loadedLine(account)}</div>
      {note !== undefined && (
        <p role="status" className="mt-1 text-zinc-200">
          {note}
        </p>
      )}
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <button
          className="rounded border border-line px-2 py-1 hover:bg-zinc-800 disabled:opacity-40"
          disabled={busy || cooling}
          onClick={() => void sync(account.id)}
        >
          {busy ? "Refreshing…" : cooling ? "Wait to refresh again" : "Refresh this month"}
        </button>
        <button
          className="rounded border border-line px-2 py-1 hover:bg-zinc-800"
          aria-expanded={calendars !== undefined}
          onClick={() => (calendars === undefined ? void loadCalendars(account.id) : useIntegrationsStore.setState((s) => {
            const rest = { ...s.calendars };
            delete rest[account.id];
            return { calendars: rest };
          }))}
        >
          Calendars
        </button>
        {confirming ? (
          <span className="ml-auto flex items-center gap-2">
            <span>Disconnect this account? Other accounts are unaffected.</span>
            <button
              className="rounded border border-red-500/60 px-2 py-1 text-red-300 hover:bg-red-500/10 disabled:opacity-40"
              disabled={busy}
              onClick={() => void remove(account.id)}
            >
              Yes, disconnect
            </button>
            <button className="rounded border border-line px-2 py-1 hover:bg-zinc-800" onClick={() => setConfirming(false)}>
              Keep
            </button>
          </span>
        ) : (
          <button
            className="ml-auto rounded border border-line px-2 py-1 text-zinc-300 hover:bg-zinc-800"
            onClick={() => setConfirming(true)}
          >
            Disconnect
          </button>
        )}
      </div>
      {calendars !== undefined && (
        <div className="mt-2 border-t border-line pt-2">
          {calendars.state === "loading" && <p className="text-zinc-400">Loading calendars…</p>}
          {calendars.state === "error" && <p className="text-amber-300">Could not load calendars: {reasonText(calendars.reason)}</p>}
          {calendars.state === "ready" && !calendars.list.loaded && (
            <p className="text-zinc-400">Calendars appear after the first month loads.</p>
          )}
          {calendars.state === "ready" && calendars.list.loaded && calendars.list.calendars.length === 0 && (
            <p className="text-zinc-400">This account has no calendars.</p>
          )}
          {calendars.state === "ready" && (
            <ul className="space-y-1">
              {calendars.list.calendars.map((c) => (
                <li key={c.id} className="flex items-center gap-2">
                  <button
                    role="switch"
                    aria-checked={c.enabled}
                    aria-label={`Show calendar ${c.name}`}
                    className="rounded border border-line px-2 py-0.5 hover:bg-zinc-800"
                    onClick={() => void toggleCalendar(account.id, c.id, !c.enabled)}
                  >
                    {c.enabled ? "On" : "Off"}
                  </button>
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

function AddSection() {
  const status = useIntegrationsStore((s) => s.status);
  const address = useIntegrationsStore((s) => s.address);
  const addDemo = useIntegrationsStore((s) => s.addDemo);
  const [label, setLabel] = useState("Demo calendar");
  const [copied, setCopied] = useState<"yes" | "no" | null>(null);
  const text = address === null ? null : webAddress(address);

  const copy = async () => {
    if (text === null) return;
    try {
      await navigator.clipboard.writeText(text);
      setCopied("yes");
    } catch {
      setCopied("no");
    }
  };

  return (
    <section aria-label="Add an account">
      <h3 className="text-xs font-semibold uppercase tracking-wide text-zinc-400">Add an account</h3>
      <p className="mt-1 text-xs text-zinc-300">
        Connecting or reconnecting an Outlook or Google account needs your browser, so it is done in the web
        app. Open this address in your browser:
      </p>
      {text !== null && (
        <div className="mt-1 flex items-center gap-2">
          <code className="select-all rounded border border-line bg-canvas px-1.5 py-0.5 text-xs">{text}</code>
          <button className="rounded border border-line px-2 py-0.5 text-xs hover:bg-zinc-800" onClick={() => void copy()}>
            Copy
          </button>
          {copied === "yes" && <span role="status" className="text-xs text-zinc-400">Copied</span>}
          {copied === "no" && <span role="status" className="text-xs text-amber-300">Could not copy: select the address instead.</span>}
        </div>
      )}
      {status?.demo_enabled === true && (
        <form
          className="mt-3 flex items-center gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            void addDemo(label);
          }}
        >
          <input
            aria-label="Demo account label"
            value={label}
            maxLength={80}
            onChange={(e) => setLabel(e.target.value)}
            className="w-52 rounded border border-line bg-canvas p-1.5 text-xs outline-none focus:border-scanner"
          />
          <button type="submit" disabled={label.trim() === ""} className="rounded border border-line px-2 py-1 text-xs hover:bg-zinc-800 disabled:opacity-40">
            Add demo account
          </button>
          <span className="text-xs text-zinc-400">Sample data, not a real calendar.</span>
        </form>
      )}
    </section>
  );
}
