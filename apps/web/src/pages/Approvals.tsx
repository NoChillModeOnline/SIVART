import { useEffect, useRef, useState } from "react";
import { ApiError, api } from "../lib/api";
import { DECIDED_LIMIT, argLines, countdownText, mergeRows, secondsLeft } from "../lib/approvals";
import { reasonText } from "../lib/reasons";
import type { ApprovalRequest } from "../lib/types";
import { usePoll } from "../lib/usePoll";
import { cn, formatTime } from "../lib/utils";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card, Notice } from "../components/ui/card";

export function useNow(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  return now;
}

/** Every value is a text node: a payload containing markup is shown literally. */
export function ArgumentList({ request }: { request: ApprovalRequest }) {
  const lines = argLines(request);
  if (lines.length === 0) return <p className="text-muted">No arguments.</p>;
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 font-mono text-sm">
      {lines.map((line) => (
        <div key={line.key} className="contents">
          <dt className="text-muted">{line.key}</dt>
          <dd className="break-all">
            {line.hidden && <Badge tone="warn">hidden</Badge>} {line.text}
          </dd>
        </div>
      ))}
    </dl>
  );
}

function tone(status: string): "ok" | "neutral" | "warn" | "bad" {
  if (status === "approved" || status === "consumed") return "ok";
  if (status === "denied") return "neutral";
  return status === "pending" ? "warn" : "bad";
}

const RING_LENGTH = 2 * Math.PI * 22;

/** The share of the request's window still left. Decorative: the countdown text carries the meaning. */
function CountdownRing({ percent, urgent }: { percent: number; urgent: boolean }) {
  return (
    <svg viewBox="0 0 52 52" width="52" height="52" aria-hidden="true" data-drain={Math.round(percent)} className="shrink-0 -rotate-90">
      <circle className="ring-track" cx="26" cy="26" r="22" fill="none" strokeWidth="4" />
      <circle
        className="ring-fill"
        data-urgent={urgent ? "true" : undefined}
        cx="26"
        cy="26"
        r="22"
        fill="none"
        strokeWidth="4"
        strokeLinecap="round"
        strokeDasharray={`${(percent / 100) * RING_LENGTH} ${RING_LENGTH}`}
      />
    </svg>
  );
}

/** Under this many seconds the countdown is emphasised, so a request about to lapse stands out. */
const URGENT_SECONDS = 60;

export function ApprovalRow({
  item,
  now,
  onDecided,
}: {
  item: ApprovalRequest;
  now: number;
  onDecided: (r: ApprovalRequest) => void;
}) {
  const [armed, setArmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const confirmRef = useRef<HTMLDivElement>(null);
  const left = secondsLeft(item.expires_at, now);
  const open = item.status === "pending";
  const lapsed = open && left <= 0;
  const canDecide = open && !lapsed;

  // Focus the highlighted arguments, not the Confirm button: a reflex Enter must not approve.
  useEffect(() => {
    if (armed) confirmRef.current?.focus();
  }, [armed]);

  const decide = async (approve: boolean) => {
    setBusy(true);
    setError("");
    try {
      onDecided(await (approve ? api.approve(item.id) : api.deny(item.id)));
    } catch (caught: unknown) {
      setError(reasonText(caught instanceof ApiError ? caught.detail : "unreachable"));
    } finally {
      setBusy(false);
      setArmed(false);
    }
  };

  // A and D act on a focused card only; approving still needs the second, explicit confirmation.
  const onKeyDown = (e: React.KeyboardEvent<HTMLElement>) => {
    if (e.target !== e.currentTarget || !canDecide || busy || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key === "a" || e.key === "A") setArmed(true);
    else if (e.key === "d" || e.key === "D") void decide(false);
  };

  const windowSeconds = Math.max(1, secondsLeft(item.expires_at, Date.parse(item.created_at)));
  const drain = open ? Math.min(100, Math.max(0, (left / windowSeconds) * 100)) : 0;

  return (
    <li>
      <Card
        aria-label={`Approval for ${item.tool}`}
        aria-keyshortcuts={canDecide ? "A D" : undefined}
        tabIndex={canDecide ? 0 : undefined}
        onKeyDown={onKeyDown}
        data-pending={open ? "true" : undefined}
        data-urgent={open && left <= URGENT_SECONDS ? "true" : undefined}
      >
        <div className="mb-4 flex flex-wrap items-center gap-x-4 gap-y-2">
          {open && <CountdownRing percent={drain} urgent={left <= URGENT_SECONDS} />}
          <h2 className="min-w-0 flex-1 font-mono text-lg [overflow-wrap:anywhere]">{item.tool}</h2>
          {open ? (
            <span className={cn("font-mono text-sm", left <= URGENT_SECONDS ? "font-semibold text-bad" : "text-warn")}>
              {countdownText(left)}
            </span>
          ) : (
            <Badge tone={tone(item.status)}>{item.status}</Badge>
          )}
        </div>
        <div
          ref={confirmRef}
          role={armed ? "group" : undefined}
          aria-label={armed ? "Confirm approval" : undefined}
          tabIndex={armed ? -1 : undefined}
          className={cn(armed && "rounded-lg border border-warn bg-warn/10 p-3")}
        >
          {armed && (
            <p className="mb-2 text-sm font-medium">
              Approve exactly this: <span className="font-mono">{item.tool}</span>
            </p>
          )}
          <ArgumentList request={item} />
        </div>
        <p className="mt-3 text-xs text-muted">
          Requested by {item.requested_by} · Created {formatTime(item.created_at)} · Expires {formatTime(item.expires_at)}
          {" "}
          · Payload hash <span className="font-mono">{item.fingerprint.slice(0, 12)}</span>
          {item.decided_at && ` · Decided ${formatTime(item.decided_at)}${item.decided_by ? ` by ${item.decided_by}` : ""}`}
        </p>
        {canDecide && (
          <div className="mt-3 flex flex-col gap-2">
            <div className="flex flex-wrap items-center gap-6">
              {armed ? (
                <>
                  <Button variant="approve" disabled={busy} onClick={() => void decide(true)}>
                    Confirm approve {item.tool}
                  </Button>
                  <Button disabled={busy} onClick={() => setArmed(false)}>
                    Cancel
                  </Button>
                </>
              ) : (
                <>
                  <Button variant="approve" disabled={busy} onClick={() => setArmed(true)}>
                    Approve
                  </Button>
                  <Button
                    variant="secondary"
                    className="border-bad bg-transparent text-bad"
                    disabled={busy}
                    onClick={() => void decide(false)}
                  >
                    Deny
                  </Button>
                </>
              )}
            </div>
            <p className="text-xs text-muted">
              With this card focused: <kbd>A</kbd> approve (you will confirm), <kbd>D</kbd> deny.
            </p>
          </div>
        )}
        {item.status === "approved" && (
          <p role="status" className="mt-3 text-sm">
            <span aria-hidden="true" className="seal mr-3 text-ok">
              Approved
            </span>
            Approved. Nothing has run yet. If this belongs to a work order, open{" "}
            <a className="text-accent underline" href="#/workflows">
              Workflows
            </a>{" "}
            and press Execute there.
          </p>
        )}
        {item.status === "denied" && (
          <p role="status" className="mt-3 text-sm">
            <span aria-hidden="true" className="seal mr-3 text-muted">
              Denied
            </span>
            Denied. Nothing will run.
          </p>
        )}
        {error && (
          <p role="alert" className="mt-2 text-bad">
            {error}
          </p>
        )}
      </Card>
    </li>
  );
}

export function Approvals() {
  const [tab, setTab] = useState<"pending" | "decided">("pending");
  const [showAll, setShowAll] = useState(false);
  // Decisions made here stay visible with the status the API returned, even after polling drops them.
  const [local, setLocal] = useState<Record<string, ApprovalRequest>>({});
  const now = useNow();
  const list = usePoll(() => api.approvals(tab === "pending" ? "pending" : undefined), 5000);
  const reload = list.reload;
  useEffect(() => {
    reload();
  }, [tab]); // eslint-disable-line react-hooks/exhaustive-deps

  const rows = mergeRows(list.data ?? [], local, tab);
  const shownRows = tab === "decided" && !showAll ? rows.slice(0, DECIDED_LIMIT) : rows;
  const decided = (r: ApprovalRequest) => {
    setLocal((prev) => ({ ...prev, [r.id]: r }));
    reload();
  };
  const waiting = rows.filter((r) => r.status === "pending").length;

  return (
    <div className="flex max-w-3xl flex-col gap-5">
      <h1 className="text-3xl">Approvals</h1>
      <div
        role="tablist"
        aria-label="Approval filter"
        className="flex gap-2"
        onKeyDown={(e) => {
          if (e.key !== "ArrowLeft" && e.key !== "ArrowRight" && e.key !== "Home" && e.key !== "End") return;
          e.preventDefault();
          const next = e.key === "ArrowLeft" || e.key === "Home" ? "pending" : "decided";
          setTab(next);
          e.currentTarget.querySelector<HTMLElement>(`[data-tab="${next}"]`)?.focus();
        }}
      >
        {(["pending", "decided"] as const).map((name) => (
          <Button
            key={name}
            id={`approvals-tab-${name}`}
            role="tab"
            data-tab={name}
            aria-controls="approvals-panel"
            tabIndex={tab === name ? 0 : -1}
            aria-selected={tab === name}
            variant={tab === name ? "secondary" : "ghost"}
            size="sm"
            onClick={() => setTab(name)}
          >
            {name === "pending" ? (list.data && tab === "pending" ? `Pending (${waiting})` : "Pending") : "Decided"}
          </Button>
        ))}
      </div>
      <div id="approvals-panel" role="tabpanel" aria-labelledby={`approvals-tab-${tab}`} className="flex flex-col gap-4">
        {list.error && !list.data && <Notice tone="bad">{reasonText(list.error.detail)}</Notice>}
        {list.error && list.data && (
          <Notice tone="warn">
            Stale: the last refresh failed ({reasonText(list.error.detail)}). Showing earlier data.
          </Notice>
        )}
        {list.loading ? (
          <p className="text-muted">Loading approvals…</p>
        ) : rows.length === 0 ? (
          !list.error && (
            <p className="text-muted">
              {tab === "pending"
                ? "Nothing is waiting for approval. New requests from runs and work orders appear here."
                : "No decided requests yet."}
            </p>
          )
        ) : (
          <>
            <ul className="grid gap-3" aria-label="Approval requests">
              {shownRows.map((item) => (
                <ApprovalRow key={item.id} item={item} now={now} onDecided={decided} />
              ))}
            </ul>
            {tab === "decided" && rows.length > DECIDED_LIMIT && !showAll && (
              <Button className="self-start" onClick={() => setShowAll(true)}>
                Show all {rows.length}
              </Button>
            )}
          </>
        )}
      </div>
    </div>
  );
}
