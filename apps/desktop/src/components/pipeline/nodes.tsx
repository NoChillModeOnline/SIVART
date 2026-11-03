import { Handle, Position, type NodeProps } from "@xyflow/react";
import type { ReactNode } from "react";
import { cn } from "../../lib/utils";
import { StatusBadge } from "../ui/badge";
import type {
  AuditorNodeT,
  PlannerNodeT,
  ScannerNodeT,
  WorkerNodeT,
} from "../../store/usePipelineStore";

const TONE = {
  scanner: "border-scanner/60",
  planner: "border-planner/60",
  worker: "border-worker/60",
  auditor: "border-auditor/60",
} as const;

function Shell({
  tone,
  title,
  status,
  children,
}: {
  tone: keyof typeof TONE;
  title: string;
  status: ScannerNodeT["data"]["status"];
  children: ReactNode;
}) {
  return (
    <div
      className={cn("w-64 rounded-md border bg-pane p-3 text-xs shadow-lg", TONE[tone])}
      data-testid={`node-${tone}`}
    >
      <Handle type="target" position={Position.Left} className="!bg-line" />
      <div className="mb-2 flex items-center justify-between">
        <span className="font-semibold uppercase tracking-wide">{title}</span>
        <StatusBadge status={status} />
      </div>
      {children}
      <Handle type="source" position={Position.Right} className="!bg-line" />
    </div>
  );
}

const Row = ({ k, v }: { k: string; v: ReactNode }) => (
  <div className="flex justify-between py-0.5">
    <span className="text-zinc-500">{k}</span>
    <span className="font-mono">{v}</span>
  </div>
);

export function ScannerNode({ data }: NodeProps<ScannerNodeT>) {
  return (
    <Shell tone="scanner" title="Scanner" status={data.status}>
      <Row k="Files discovered" v={data.files} />
      <Row k="Dependencies matched" v={data.dependencies} />
      <Row k="Context injected" v={`${(data.contextBytes / 1024).toFixed(1)} KB`} />
    </Shell>
  );
}

export function PlannerNode({ data }: NodeProps<PlannerNodeT>) {
  return (
    <Shell tone="planner" title="Planner" status={data.status}>
      <Row k="Strategy steps" v={data.steps.length} />
      <Row k="Permissions" v={data.permissions.join(", ") || "none"} />
      <Row k="Tools" v={data.tools.join(", ") || "none"} />
    </Shell>
  );
}

export function WorkerNode({ data }: NodeProps<WorkerNodeT>) {
  return (
    <Shell tone="worker" title="Worker" status={data.status}>
      {data.threads.length === 0 && <div className="text-zinc-500">No sub-agents spawned</div>}
      {data.threads.map((t) => (
        <div key={t.id} className="py-1">
          <div className="flex justify-between">
            <span className="truncate">{t.label}</span>
            <span className="font-mono">{Math.round(t.progress * 100)}%</span>
          </div>
          <div className="mt-0.5 h-1 rounded bg-line">
            <div className="h-1 rounded bg-worker" style={{ width: `${t.progress * 100}%` }} />
          </div>
        </div>
      ))}
    </Shell>
  );
}

export function AuditorNode({ data }: NodeProps<AuditorNodeT>) {
  return (
    <Shell tone="auditor" title="Auditor" status={data.status}>
      <Row k="Tests" v={`${data.tests.passed} pass / ${data.tests.failed} fail`} />
      <Row k="Lint" v={data.lint} />
      <Row k="Assertions" v={data.assertions} />
    </Shell>
  );
}
