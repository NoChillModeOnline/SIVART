import { Handle, Position, type NodeProps } from "@xyflow/react";
import { Brain, ClipboardCheck, Cog, ScanSearch } from "lucide-react";
import type { ReactNode } from "react";
import type { NodeStatus } from "../../lib/types";
import { useTilt } from "../../lib/useTilt";
import { cn } from "../../lib/utils";
import { StatusBadge } from "../ui/badge";
import type {
  AuditorNodeT,
  PlannerNodeT,
  ScannerNodeT,
  WorkerNodeT,
} from "../../store/usePipelineStore";

const TONE = {
  scanner: {
    ring: "border-scanner shadow-[0_0_22px_-4px_var(--c-scanner)]",
    head: "bg-scanner/20 text-scanner",
    bar: "bg-scanner",
  },
  planner: {
    ring: "border-planner shadow-[0_0_22px_-4px_var(--c-planner)]",
    head: "bg-planner/20 text-planner",
    bar: "bg-planner",
  },
  worker: {
    ring: "border-worker shadow-[0_0_22px_-4px_var(--c-worker)]",
    head: "bg-worker/20 text-worker",
    bar: "bg-worker",
  },
  auditor: {
    ring: "border-auditor shadow-[0_0_22px_-4px_var(--c-auditor)]",
    head: "bg-auditor/20 text-auditor",
    bar: "bg-auditor",
  },
} as const;
type Tone = keyof typeof TONE;

/** Idle: empty. Running: sweeping indeterminate bar. Completed: full. Failed: crimson, full. */
function StatusBar({ tone, status, value }: { tone: Tone; status: NodeStatus; value?: number | undefined }) {
  const failed = status === "failed";
  return (
    <div className="mt-1.5 h-1.5 overflow-hidden rounded bg-line" role="presentation">
      {value !== undefined ? (
        <div className={cn("h-full rounded", TONE[tone].bar)} style={{ width: `${value * 100}%` }} />
      ) : status === "running" ? (
        <div className={cn("node-sweep h-full w-1/3 rounded", TONE[tone].bar)} />
      ) : (
        <div
          className={cn("h-full rounded", failed ? "bg-fault" : TONE[tone].bar)}
          style={{ width: status === "completed" || failed ? "100%" : "0%" }}
        />
      )}
    </div>
  );
}

function Shell({
  tone,
  title,
  icon,
  status,
  note,
  model,
  children,
}: {
  tone: Tone;
  title: string;
  icon: ReactNode;
  status: NodeStatus;
  note: string | null;
  model: string | null;
  children: ReactNode;
}) {
  const t = TONE[tone];
  const tilt = useTilt<HTMLDivElement>(8);
  return (
    <div
      className={cn(
        "tilt w-60 overflow-hidden rounded-lg border-2 bg-pane/95 text-xs",
        status === "failed" ? "border-fault" : t.ring,
        (status === "idle" || status === "not_reported" || status === "not_run") && "opacity-70",
        status === "queued" && "opacity-85",
        status === "running" && "node-live",
      )}
      data-testid={`node-${tone}`}
      ref={tilt.ref}
      onPointerMove={tilt.onPointerMove}
      onPointerLeave={tilt.onPointerLeave}
    >
      <Handle type="target" position={Position.Top} className="!bg-line" />
      <div className={cn("flex items-center justify-between px-3 py-1.5", t.head)}>
        <span className="flex items-center gap-1.5 text-sm font-semibold">
          {icon}
          {title}
        </span>
        <StatusBadge status={status} />
      </div>
      <div className="px-3 py-2">
        {model !== null && <Row k="Model" v={<span className="break-all">{model}</span>} />}
        {children}
        {status === "not_reported" && (
          <p className="mt-1.5 text-xs text-zinc-500" title="Skills do not report planning, so this stage is not drawn as done.">
            – not reported
          </p>
        )}
        {note !== null && (
          <p role="alert" className="mt-1.5 break-all font-mono text-xs text-fault">
            {note}
          </p>
        )}
      </div>
      <Handle type="source" position={Position.Bottom} className="!bg-line" />
    </div>
  );
}

/** The run status gives no counts yet, so zero means "not reported", not "none found". */
const dash = (n: number): number | string => (n === 0 ? "–" : n);

const Row = ({ k, v }: { k: string; v: ReactNode }) => (
  <div className="flex justify-between py-0.5">
    <span className="text-zinc-400">{k}</span>
    <span className="font-mono">{v}</span>
  </div>
);

export function ScannerNode({ data }: NodeProps<ScannerNodeT>) {
  return (
    <Shell tone="scanner" title="Scanner" icon={<ScanSearch size={14} />} status={data.status} note={data.note} model={data.model}>
      <Row k="Files discovered" v={dash(data.files)} />
      <Row k="Dependencies" v={dash(data.dependencies)} />
      <Row k="Context injected" v={data.contextBytes === 0 ? "–" : `${(data.contextBytes / 1024).toFixed(1)} KB`} />
      <StatusBar tone="scanner" status={data.status} />
    </Shell>
  );
}

export function PlannerNode({ data }: NodeProps<PlannerNodeT>) {
  return (
    <Shell tone="planner" title="Planner" icon={<Brain size={14} />} status={data.status} note={data.note} model={data.model}>
      <Row k="Strategy steps" v={dash(data.steps.length)} />
      <Row k="Permissions" v={data.permissions.join(", ") || "–"} />
      <Row k="Tools" v={data.tools.join(", ") || "–"} />
      <StatusBar tone="planner" status={data.status} />
    </Shell>
  );
}

export function WorkerNode({ data }: NodeProps<WorkerNodeT>) {
  return (
    <Shell tone="worker" title="Worker" icon={<Cog size={14} />} status={data.status} note={data.note} model={data.model}>
      {data.threads.length === 0 && <div className="text-zinc-400">No sub-agents spawned</div>}
      {data.threads.map((t) => (
        <div key={t.id} className="py-0.5">
          <div className="flex justify-between">
            <span className="truncate">{t.label}</span>
            <span className="font-mono">{Math.round(t.progress * 100)}%</span>
          </div>
          <StatusBar tone="worker" status={data.status} value={t.progress > 0 ? t.progress : undefined} />
        </div>
      ))}
      {data.threads.length === 0 && <StatusBar tone="worker" status={data.status} />}
    </Shell>
  );
}

export function AuditorNode({ data }: NodeProps<AuditorNodeT>) {
  return (
    <Shell tone="auditor" title="Auditor" icon={<ClipboardCheck size={14} />} status={data.status} note={data.note} model={data.model}>
      <Row k="Tests" v={data.tests.passed + data.tests.failed === 0 ? "–" : `${data.tests.passed} pass / ${data.tests.failed} fail`} />
      <Row k="Lint" v={data.lint === "pending" ? "–" : data.lint} />
      <Row k="Assertions" v={dash(data.assertions)} />
      <StatusBar tone="auditor" status={data.status} />
    </Shell>
  );
}
