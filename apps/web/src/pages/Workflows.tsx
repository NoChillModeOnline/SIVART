import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ApiError, api } from "../lib/api";
import { reasonText } from "../lib/reasons";
import type { WorkOrderDetail, WorkOrderStatus, WorkOrderSummary } from "../lib/types";
import { usePoll } from "../lib/usePoll";
import { formatTime } from "../lib/utils";
import {
  DEMO_NOTICE,
  canCancel,
  canExecute,
  canReconcile,
  detailText,
  isStale,
  statusLabel,
  statusTone,
} from "../lib/workorders";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card, CardTitle, Notice } from "../components/ui/card";

function useNow(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 5000);
    return () => window.clearInterval(timer);
  }, []);
  return now;
}

export function WorkOrderBadge({
  status,
  updatedAt,
  now = Date.now(),
}: {
  status: WorkOrderStatus;
  updatedAt?: string;
  now?: number;
}) {
  return (
    <span className="inline-flex items-center gap-1">
      <Badge tone={statusTone(status)}>{statusLabel(status)}</Badge>
      {updatedAt && isStale(status, updatedAt, now) && <Badge tone="warn">stale</Badge>}
    </span>
  );
}

/** Only the fake adapter is a demo; a real adapter (an Obsidian note) is never labelled as one. */
function isDemo(adapter: string | undefined): boolean {
  return adapter === undefined || adapter === "fake";
}

export function DemoNotice() {
  return <Notice tone="warn">{DEMO_NOTICE}</Notice>;
}

function List() {
  const list = usePoll(() => api.workOrders(), 3000);
  const now = useNow();
  const rows: WorkOrderSummary[] = list.data ?? [];
  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-3xl">Workflows</h1>
      {list.error && !list.data && <Notice tone="bad">{reasonText(list.error.detail)}</Notice>}
      {list.error && list.data && (
        <Notice tone="warn">
          Stale: the last refresh failed ({reasonText(list.error.detail)}). Showing earlier data.
        </Notice>
      )}
      {list.loading ? (
        <p className="text-muted">Loading work orders…</p>
      ) : rows.length === 0 ? (
        !list.error && <p className="text-muted">No work orders yet. Start one from Command.</p>
      ) : (
        <ul className="grid gap-2" aria-label="Work orders">
          {rows.map((row) => (
            <li key={row.id}>
              <Card className="flex flex-wrap items-center justify-between gap-2 p-3">
                <Link className="font-medium underline" to={`/workflows/${row.id}`}>
                  {row.title ?? "(no title)"}
                </Link>
                <span className="flex items-center gap-2 text-sm text-muted">
                  {row.reason && <span>{reasonText(row.reason)}</span>}
                  <WorkOrderBadge status={row.status} updatedAt={row.updated_at} now={now} />
                  <span>{formatTime(row.updated_at)}</span>
                </span>
              </Card>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function Detail({ id }: { id: string }) {
  const poll = usePoll(() => api.workOrder(id), 3000);
  const now = useNow();
  const [local, setLocal] = useState<WorkOrderDetail | null>(null);
  const [armedCancel, setArmedCancel] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  // The newest of (poll, action result) wins by updated_at.
  const polled = poll.data;
  const order =
    local && (!polled || local.updated_at >= polled.updated_at) ? local : (polled ?? local);

  const act = async (call: (id: string) => Promise<WorkOrderDetail>) => {
    setBusy(true);
    setError("");
    try {
      setLocal(await call(id));
    } catch (caught: unknown) {
      setError(reasonText(caught instanceof ApiError ? caught.detail : "unreachable"));
    } finally {
      setBusy(false);
      setArmedCancel(false);
    }
  };

  if (!order) {
    return poll.error ? (
      <Notice tone="bad">{reasonText(poll.error.detail)}</Notice>
    ) : (
      <p className="text-muted">Loading work order…</p>
    );
  }
  const { approval, receipt, verification } = order;
  const done = order.status === "completed";

  return (
    <div className="flex flex-col gap-4">
      <p>
        <Link className="underline" to="/workflows">
          All workflows
        </Link>
      </p>
      <h1 className="text-3xl">{order.title ?? "Work order"}</h1>
      <Card aria-label="Work order">
        <CardTitle aside={<WorkOrderBadge status={order.status} updatedAt={order.updated_at} now={now} />}>
          Status
        </CardTitle>
        {order.reason && <p className="mb-2 text-sm">{reasonText(order.reason)}</p>}
        {done && (
          <p className="mb-2 text-sm font-medium">
            Completed and verified{isDemo(receipt?.adapter) ? " (demo adapter)" : ""}.
          </p>
        )}
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
          <dt className="text-muted">Type</dt>
          <dd>{order.type ?? "none"}</dd>
          <dt className="text-muted">Steps</dt>
          <dd>{order.steps.map((s) => `${s.seq}. ${s.tool}`).join(", ") || "none"}</dd>
          <dt className="text-muted">Updated</dt>
          <dd>{formatTime(order.updated_at)}</dd>
        </dl>
      </Card>

      {approval && (
        <Card aria-label="Approval">
          <CardTitle aside={<Badge
                tone={["approved", "consumed"].includes(approval.status) ? "ok" : approval.status === "pending" ? "warn" : "neutral"}
              >
                {approval.status}
              </Badge>}>Approval</CardTitle>
          <p className="text-sm">Expires {formatTime(approval.expires_at)}</p>
          {approval.status === "pending" && (
            <p className="mt-1 text-sm">
              Waiting for your decision on the <Link className="underline" to="/approvals">Approvals</Link> page.
            </p>
          )}
        </Card>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <Button
          variant="primary"
          disabled={busy || !canExecute(order)}
          onClick={() => void act(api.executeWorkOrder)}
        >
          Execute
        </Button>
        {canCancel(order.status) &&
          (armedCancel ? (
            <>
              <Button variant="danger" disabled={busy} onClick={() => void act(api.cancelWorkOrder)}>
                Confirm cancel
              </Button>
              <Button disabled={busy} onClick={() => setArmedCancel(false)}>
                Keep it
              </Button>
            </>
          ) : (
            <Button variant="danger" disabled={busy} onClick={() => setArmedCancel(true)}>
              Cancel
            </Button>
          ))}
        {canReconcile(order.status) && (
          <Button disabled={busy} onClick={() => void act(api.reconcileWorkOrder)}>
            Reconcile
          </Button>
        )}
      </div>
      {armedCancel && (
        <Notice tone="warn">
          Cancelling stops future steps. It does not undo an action that already ran.
        </Notice>
      )}
      {error && (
        <p role="alert" className="text-bad">
          {error}
        </p>
      )}

      {receipt && (
        <Card aria-label="Receipt">
          <CardTitle aside={<Badge tone="ok">{receipt.source}</Badge>}>Completed action (receipt)</CardTitle>
          {isDemo(receipt.adapter) && <DemoNotice />}
          <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
            <dt className="text-muted">Tool</dt>
            <dd className="font-mono">{receipt.tool}</dd>
            <dt className="text-muted">Adapter</dt>
            <dd>{receipt.adapter}</dd>
            <dt className="text-muted">Recorded</dt>
            <dd>{formatTime(receipt.recorded_at)}</dd>
          </dl>
          {order.status === "cancelled" && (
            <p className="mt-2 text-sm">This action ran before the cancellation and was not undone.</p>
          )}
        </Card>
      )}

      {verification && (
        <Card aria-label="Verification">
          <CardTitle
            aside={
              <Badge tone={verification.status === "passed" ? "ok" : "bad"}>{verification.status}</Badge>
            }
          >
            Verification
          </CardTitle>
          <p className="text-sm">
            {verification.verifier}: {reasonText(verification.reason)}
          </p>
          <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 font-mono text-xs">
            {Object.entries(verification.evidence).map(([key, value]) => (
              <div key={key} className="contents">
                <dt className="text-muted">{key}</dt>
                <dd className="break-all">{String(value)}</dd>
              </div>
            ))}
          </dl>
        </Card>
      )}

      <Card aria-label="History">
        <CardTitle>History</CardTitle>
        <ol className="flex flex-col gap-2 text-sm">
          {[...order.history]
            .sort((a, b) => a.seq - b.seq)
            .map((event) => (
              <li key={event.seq}>
                <span className="text-muted">{formatTime(event.at)}</span>{" "}
                {event.kind === "status" ? (
                  <span>
                    Status: {event.from_status ? `${statusLabel(event.from_status)} to ` : ""}
                    {event.to_status ? statusLabel(event.to_status) : "?"}
                  </span>
                ) : event.kind === "action_completed" ? (
                  <span>Action completed</span>
                ) : (
                  <span>Verification recorded</span>
                )}
                {event.reason && <span>{` (${reasonText(event.reason)})`}</span>}
                {Object.keys(event.detail).length > 0 && (
                  <span className="font-mono text-xs text-muted">{` [${detailText(event.detail)}]`}</span>
                )}
              </li>
            ))}
        </ol>
      </Card>
    </div>
  );
}

export function Workflows() {
  const { id } = useParams();
  return id ? <Detail key={id} id={id} /> : <List />;
}
