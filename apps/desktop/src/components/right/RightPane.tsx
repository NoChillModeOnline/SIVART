import * as Accordion from "@radix-ui/react-accordion";
import { ChevronDown, RotateCcw } from "lucide-react";
import { useEffect, useState } from "react";
import { STAGES, type Stage } from "../../lib/types";
import { cn, formatDuration } from "../../lib/utils";
import { stageIndex, useAgentStore } from "../../store/useAgentStore";
import { Badge } from "../ui/badge";
import { Button } from "../ui/button";

const STAGE_TONE: Record<Stage, string> = {
  SCANNER: "bg-scanner",
  PLANNER: "bg-planner",
  WORKER: "bg-worker",
  AUDITOR: "bg-auditor",
};

function Rail() {
  const current = useAgentStore((s) => s.stage);
  return (
    <ol className="space-y-0" aria-label="Pipeline stages">
      {STAGES.map((stage, i) => {
        const done = i < stageIndex(current);
        const active = stage === current;
        return (
          <li key={stage} className="flex gap-3" aria-current={active ? "step" : undefined}>
            <div className="flex flex-col items-center">
              <span
                className={cn(
                  "h-3 w-3 rounded-full border border-line",
                  (done || active) && STAGE_TONE[stage],
                  active && "ring-2 ring-white/30",
                )}
              />
              {i < STAGES.length - 1 && <span className="h-6 w-px bg-line" />}
            </div>
            <span className={cn("text-xs", active ? "font-semibold text-zinc-100" : "text-zinc-500")}>
              {stage}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

function useNow(intervalMs: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(t);
  }, [intervalMs]);
  return now;
}

export function RightPane() {
  const subAgents = useAgentStore((s) => s.subAgents);
  const checkpoints = useAgentStore((s) => s.checkpoints);
  const rewindTo = useAgentStore((s) => s.rewindTo);
  const now = useNow(1000);
  const agents = Object.values(subAgents);

  return (
    <aside className="flex h-full flex-col gap-4 overflow-auto bg-pane p-3" aria-label="Pipeline and sub-agents">
      <section>
        <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-zinc-400">SPWA pipeline</h2>
        <Rail />
      </section>

      <section>
        <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-zinc-400">Sub-agents</h2>
        {agents.length === 0 && <p className="text-xs text-zinc-500">None running.</p>}
        <Accordion.Root type="multiple" className="space-y-1">
          {agents.map((a) => (
            <Accordion.Item key={a.runId} value={a.runId} className="rounded border border-line">
              <Accordion.Header>
                <Accordion.Trigger className="group flex w-full items-center justify-between p-2 text-xs">
                  <span className="truncate">{a.task}</span>
                  <span className="flex items-center gap-2">
                    <Badge className={a.status === "failed" ? "text-fault" : a.status === "completed" ? "text-auditor" : "text-worker"}>
                      {a.status}
                    </Badge>
                    <ChevronDown size={13} className="transition-transform group-data-[state=open]:rotate-180" />
                  </span>
                </Accordion.Trigger>
              </Accordion.Header>
              <Accordion.Content className="space-y-1 border-t border-line p-2 font-mono text-[11px] text-zinc-400">
                <div>run {a.runId.slice(0, 8)}</div>
                <div>pid {a.pid ?? "n/a"}</div>
                <div>elapsed {formatDuration(now - a.startedAt)}</div>
              </Accordion.Content>
            </Accordion.Item>
          ))}
        </Accordion.Root>
      </section>

      <section className="mt-auto">
        <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-zinc-400">Checkpoints</h2>
        {checkpoints.length === 0 && <p className="text-xs text-zinc-500">No checkpoints yet.</p>}
        <ul className="space-y-1">
          {[...checkpoints].reverse().map((c) => (
            <li key={c.id} className="flex items-center justify-between text-xs">
              <span className="truncate">{c.label}</span>
              <Button variant="ghost" size="sm" onClick={() => rewindTo(c.id)} aria-label={`Rewind to ${c.label}`}>
                <RotateCcw size={12} /> Rewind
              </Button>
            </li>
          ))}
        </ul>
      </section>
    </aside>
  );
}
