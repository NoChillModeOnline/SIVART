import type { HTMLAttributes } from "react";
import type { NodeStatus } from "../../lib/types";
import { cn } from "../../lib/utils";

export function Badge({ className, ...props }: HTMLAttributes<HTMLSpanElement>) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full border border-line bg-current/10 px-2 py-0.5 font-mono text-xs text-zinc-300",
        className,
      )}
      {...props}
    />
  );
}

const STATUS_STYLE: Record<NodeStatus, string> = {
  idle: "text-zinc-400",
  queued: "text-zinc-300 border-zinc-500/60",
  not_reported: "text-zinc-500",
  not_run: "text-zinc-500",
  running: "text-worker border-worker/50",
  blocked_for_approval: "text-planner border-planner/50",
  completed: "text-auditor border-auditor/50",
  failed: "text-fault border-fault/50",
};

export function StatusBadge({ status }: { status: NodeStatus }) {
  return <Badge className={STATUS_STYLE[status]}>{status.replaceAll("_", " ")}</Badge>;
}
