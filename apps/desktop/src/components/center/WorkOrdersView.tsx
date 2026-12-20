import { ArrowLeft, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { ipc } from "../../lib/ipc";
import { reasonText } from "../../lib/reasons";
import type { WorkOrderAction, WorkOrderDetail, WorkOrderSummary } from "../../lib/types";
import { cn } from "../../lib/utils";
import {
  ago,
  canCancel,
  canExecute,
  canReconcile,
  isStale,
  matchesFilter,
  statusLabel,
  statusTone,
  type OrderFilter,
  type Tone,
} from "../../lib/workorders";
import { useApprovalStore } from "../../store/useApprovalStore";
import { useWorkOrdersStore } from "../../store/useWorkOrdersStore";
import { HoldButton } from "../ui/hold-button";

const POLL_MS = 5_000;
const TONE_CLASS: Record<Tone, string> = {
  neutral: "text-zinc-400 border-zinc-500/50",
  accent: "text-worker border-worker/50",
  ok: "text-auditor border-auditor/50",
  warn: "text-planner border-planner/50",
  bad: "text-fault border-fault/50",
};
const FILTERS: { id: OrderFilter; label: string }[] = [
  { id: "all", label: "All" },
  { id: "needs_action", label: "Needs action" },
  { id: "finished", label: "Finished" },
];

function StatusPill({ status }: { status: WorkOrderSummary["status"] }) {
  return (
    <span className={cn("inline-flex rounded-full border px-2 py-0.5 font-mono text-xs", TONE_CLASS[statusTone(status)])}>
      {statusLabel(status)}
    </span>
  );
}

/** Work orders: a list and a detail pane. Titles and reasons are text nodes, never markup. */
export function WorkOrdersView() {
  const { orders, loaded, error, refresh } = useWorkOrdersStore();
  const [filter, setFilter] = useState<OrderFilter>("all");
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<WorkOrderDetail | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [armedCancel, setArmedCancel] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const openApprovals = useApprovalStore((s) => s.setModalOpen);

  const loadDetail = useCallback(async (id: string) => {
    try {
      setDetail(await ipc.workOrder(id));
      setDetailError(null);
    } catch (e) {
      setDetailError(typeof e === "string" ? e : "unknown");
    }
  }, []);

  const reload = useCallback(async () => {
    setNow(Date.now());
    await refresh();
    if (selected !== null) await loadDetail(selected);
  }, [refresh, loadDetail, selected]);

  // Ask now, then every few seconds while the window is visible.
  useEffect(() => {
    void reload();
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") void reload();
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [reload]);

  const choose = (id: string) => {
    setSelected(id);
    setDetail(null);
    setDetailError(null);
    setActionError(null);
    setArmedCancel(false);
  };

  const act = async (id: string, action: WorkOrderAction) => {
    setBusy(true);
    setActionError(null);
    try {
      setDetail(await ipc.workOrderAction(id, action));
      setArmedCancel(false);
      await refresh();
    } catch (e) {
      setActionError(typeof e === "string" ? e : "unknown");
      await loadDetail(id); // show where it really stands
    } finally {
      setBusy(false);
    }
  };

  const shown = orders.filter((o) => matchesFilter(o.status, filter));

  return (
    <div className="flex h-full min-h-0 flex-col gap-2 p-3 text-sm">
      <div className="flex items-center gap-2">
        <h2 className="text-base font-medium">Work orders</h2>
        <label className="ml-auto flex items-center gap-1 text-xs text-zinc-400">
          Show
          <select
            aria-label="Filter"
            value={filter}
            onChange={(e) => setFilter(e.target.value as OrderFilter)}
            className="rounded border border-line bg-canvas px-1 py-1 text-zinc-200"
          >
            {FILTERS.map((f) => (
              <option key={f.id} value={f.id}>
                {f.label}
              </option>
            ))}
          </select>
        </label>
        <button className="flex items-center gap-1 rounded border border-line px-2 py-1 text-xs" onClick={() => void reload()}>
          <RefreshCw size={12} /> Refresh
        </button>
      </div>

      {error !== null && (
        <p role="alert" className="text-xs text-worker">
          {loaded ? "Stale: the last refresh failed (" : "Could not load work orders ("}
          {reasonText(error)})
          {loaded ? ". Showing earlier data." : "."}
        </p>
      )}

      <div className="grid min-h-0 flex-1 gap-3 md:grid-cols-[20rem_minmax(0,1fr)]">
        <ul aria-label="Work orders" className={cn("min-h-0 overflow-auto rounded border border-line", selected !== null && "hidden md:block")}>
          {!loaded && error === null && <li className="p-3 text-zinc-400">Loading…</li>}
          {loaded && orders.length === 0 && (
            <li className="p-3 text-zinc-400">No work orders yet. Submit one from the web app (Workflows).</li>
          )}
          {loaded && orders.length > 0 && shown.length === 0 && <li className="p-3 text-zinc-400">Nothing matches this filter.</li>}
          {shown.map((o) => (
            <li key={o.id}>
              <button
                aria-current={o.id === selected}
                onClick={() => choose(o.id)}
                className={cn("block w-full border-b border-line px-3 py-2 text-left hover:bg-zinc-800/60", o.id === selected && "bg-zinc-800/80")}
              >
                <StatusPill status={o.status} />
                {isStale(o.status, o.updated_at, now) && <span className="ml-2 text-xs text-planner">stale</span>}
                <div className="mt-1 truncate font-medium">{o.title ?? "(no title)"}</div>
                <div className="text-xs text-zinc-400">
                  {o.reason !== null && <>{reasonText(o.reason)} · </>}
                  {ago(o.updated_at, now)}
                </div>
              </button>
            </li>
          ))}
        </ul>

        <section aria-label="Work order detail" className={cn("min-h-0 overflow-auto rounded border border-line p-3", selected === null && "hidden md:block")}>
          {selected === null && <p className="text-zinc-400">Select a work order.</p>}
          {selected !== null && (
            <button className="mb-2 flex items-center gap-1 text-xs text-zinc-400 md:hidden" onClick={() => setSelected(null)}>
              <ArrowLeft size={12} /> Back
            </button>
          )}
          {selected !== null && detail === null && detailError === null && <p className="text-zinc-400">Loading…</p>}
          {selected !== null && detailError !== null && detail === null && (
            <p role="alert" className="text-worker">{reasonText(detailError)}</p>
          )}
          {detail !== null && (
            <Detail
              order={detail}
              now={now}
              busy={busy}
              armed={armedCancel}
              error={actionError}
              onArm={setArmedCancel}
              onAct={(a) => void act(detail.id, a)}
              onOpenApprovals={() => openApprovals(true)}
            />
          )}
        </section>
      </div>
    </div>
  );
}

function Detail({
  order,
  now,
  busy,
  armed,
  error,
  onArm,
  onAct,
  onOpenApprovals,
}: {
  order: WorkOrderDetail;
  now: number;
  busy: boolean;
  armed: boolean;
  error: string | null;
  onArm: (armed: boolean) => void;
  onAct: (action: WorkOrderAction) => void;
  onOpenApprovals: () => void;
}) {
  const demo = order.receipt?.adapter ?? (order.steps.some((s) => s.tool.startsWith("fake.")) ? "fake" : null);
  return (
    <div className="flex flex-col gap-3">
      <div>
        <h3 className="flex items-center gap-2 text-base font-medium">
          <span>{order.title ?? "(no title)"}</span>
          <StatusPill status={order.status} />
        </h3>
        <p className="text-xs text-zinc-400">
          {order.type ?? "no type"}
          {demo === "fake" && <> · <b className="text-planner">fake adapter (demo): no real task system is touched</b></>}
        </p>
        {order.reason !== null && <p className="mt-1 text-xs">{reasonText(order.reason)}</p>}
      </div>

      {order.approval !== null && (
        <div className="rounded border border-line p-2">
          <div className="text-xs uppercase text-zinc-400">Approval</div>
          <div className="flex items-center gap-2">
            <span>{order.approval.status}</span>
            {order.approval.status === "pending" && (
              <button className="rounded border border-line px-2 py-1 text-xs" onClick={onOpenApprovals}>
                Open approvals
              </button>
            )}
          </div>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2">
        {canExecute(order) && !busy ? (
          <HoldButton label="Hold to execute" onActivate={() => onAct("execute")} className="rounded bg-planner px-3 py-1.5 font-medium text-black">
            Hold to execute
          </HoldButton>
        ) : (
          <button disabled title="Execute unlocks once the approval is approved" className="rounded border border-line px-3 py-1.5 opacity-40">
            Hold to execute
          </button>
        )}
        {canCancel(order.status) &&
          (armed ? (
            <>
              <button disabled={busy} className="rounded border border-fault px-3 py-1.5 text-fault" onClick={() => onAct("cancel")}>
                Confirm cancel
              </button>
              <button disabled={busy} className="rounded border border-line px-3 py-1.5" onClick={() => onArm(false)}>
                Keep it
              </button>
            </>
          ) : (
            <button disabled={busy} className="rounded border border-fault px-3 py-1.5 text-fault" onClick={() => onArm(true)}>
              Cancel
            </button>
          ))}
        {canReconcile(order.status) && (
          <button disabled={busy} className="rounded border border-line px-3 py-1.5" onClick={() => onAct("reconcile")}>
            Reconcile
          </button>
        )}
      </div>
      {armed && <p className="text-xs text-planner">Cancelling stops future steps. It does not undo an action that already ran.</p>}
      {error !== null && (
        <p role="alert" className="text-fault">{reasonText(error)}</p>
      )}

      {order.receipt !== null && (
        <div className="rounded border border-line p-2">
          <div className="text-xs uppercase text-zinc-400">Receipt</div>
          <div className="font-mono text-xs">{order.receipt.tool} · {order.receipt.source} · {order.receipt.adapter}</div>
        </div>
      )}
      {order.verification !== null && (
        <div className="rounded border border-line p-2">
          <div className="text-xs uppercase text-zinc-400">Verification</div>
          <div>{order.verification.status}: {reasonText(order.verification.reason)}</div>
        </div>
      )}

      <div>
        <div className="text-xs uppercase text-zinc-400">History</div>
        <ul className="text-xs text-zinc-300">
          {order.history.map((h) => (
            <li key={h.seq}>
              <span className="font-mono">{ago(h.at, now)}</span>{" "}
              {h.kind === "status"
                ? `${h.from_status !== null ? `${statusLabel(h.from_status)} → ` : ""}${h.to_status !== null ? statusLabel(h.to_status) : "?"}`
                : h.kind.replaceAll("_", " ")}
              {h.reason !== null && ` (${reasonText(h.reason)})`}
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
