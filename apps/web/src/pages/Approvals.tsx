import { useEffect, useState } from "react";
import { ApiError, api } from "../lib/api";
import { argLines, countdownText, mergeRows, secondsLeft } from "../lib/approvals";
import { reasonText } from "../lib/reasons";
import type { ApprovalRequest } from "../lib/types";
import { usePoll } from "../lib/usePoll";
import { formatTime } from "../lib/utils";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card, CardTitle, Notice } from "../components/ui/card";

function useNow(): number {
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
    <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 font-mono text-xs">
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

function ApprovalRow({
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
  const left = secondsLeft(item.expires_at, now);
  const open = item.status === "pending";
  const lapsed = open && left <= 0;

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

  return (
    <li>
      <Card aria-label={`Approval for ${item.tool}`}>
        <CardTitle aside={<Badge tone={tone(lapsed ? "expired" : item.status)}>{lapsed ? "expired" : item.status}</Badge>}>
          {item.tool}
        </CardTitle>
        <dl className="mb-3 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
          <dt className="text-muted">Requested by</dt>
          <dd>{item.requested_by}</dd>
          <dt className="text-muted">Created</dt>
          <dd>{formatTime(item.created_at)}</dd>
          <dt className="text-muted">Expires</dt>
          <dd>
            {formatTime(item.expires_at)}
            {open && <span className="ml-2 font-medium">({countdownText(left)})</span>}
          </dd>
          <dt className="text-muted">Payload hash</dt>
          <dd className="font-mono text-xs">{item.fingerprint.slice(0, 12)}</dd>
          {item.decided_at && (
            <>
              <dt className="text-muted">Decided</dt>
              <dd>
                {formatTime(item.decided_at)}
                {item.decided_by ? ` by ${item.decided_by}` : ""}
              </dd>
            </>
          )}
        </dl>
        <h3 className="mb-1 text-sm font-semibold">Arguments (redacted)</h3>
        <ArgumentList request={item} />
        {open && !lapsed && (
          <div className="mt-3 flex flex-col gap-2">
            {armed && (
              <div role="group" aria-label="Confirm approval" className="rounded-md border border-warn p-3">
                <p className="mb-2 text-sm font-medium">
                  Approve exactly this: <span className="font-mono">{item.tool}</span>
                </p>
                <ArgumentList request={item} />
              </div>
            )}
            <div className="flex flex-wrap items-center gap-2">
              {armed ? (
                <>
                  <Button autoFocus variant="primary" disabled={busy} onClick={() => void decide(true)}>
                    Confirm approve {item.tool}
                  </Button>
                  <Button disabled={busy} onClick={() => setArmed(false)}>
                    Cancel
                  </Button>
                </>
              ) : (
                <>
                  <Button variant="primary" disabled={busy} onClick={() => setArmed(true)}>
                    Approve
                  </Button>
                  <Button variant="danger" disabled={busy} onClick={() => void decide(false)}>
                    Deny
                  </Button>
                </>
              )}
            </div>
          </div>
        )}
        {item.status === "approved" && (
          <p className="mt-3 text-sm">
            Approved. Nothing has run yet: press Execute (on its work order, if it belongs to one).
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
  // Decisions made here stay visible with the status the API returned, even after polling drops them.
  const [local, setLocal] = useState<Record<string, ApprovalRequest>>({});
  const now = useNow();
  const list = usePoll(() => api.approvals(tab === "pending" ? "pending" : undefined), 5000);
  const reload = list.reload;
  useEffect(() => {
    reload();
  }, [tab]); // eslint-disable-line react-hooks/exhaustive-deps

  const rows = mergeRows(list.data ?? [], local, tab);
  const decided = (r: ApprovalRequest) => {
    setLocal((prev) => ({ ...prev, [r.id]: r }));
    reload();
  };

  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-lg font-semibold">Approvals</h1>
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
            role="tab"
            data-tab={name}
            tabIndex={tab === name ? 0 : -1}
            aria-selected={tab === name}
            variant={tab === name ? "primary" : "secondary"}
            size="sm"
            onClick={() => setTab(name)}
          >
            {name === "pending" ? "Pending" : "Decided"}
          </Button>
        ))}
      </div>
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
            {tab === "pending" ? "Nothing is waiting for approval." : "No decided requests yet."}
          </p>
        )
      ) : (
        <ul className="grid gap-3 lg:grid-cols-2" aria-label="Approval requests">
          {rows.map((item) => (
            <ApprovalRow key={item.id} item={item} now={now} onDecided={decided} />
          ))}
        </ul>
      )}
    </div>
  );
}
