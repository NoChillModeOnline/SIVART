import { RotateCcw } from "lucide-react";
import { useEffect, useState } from "react";
import { ipc } from "../../lib/ipc";
import { reasonText } from "../../lib/reasons";
import type { RunReport, RunSummary } from "../../lib/types";
import { cn, formatDuration } from "../../lib/utils";
import { useRunsStore } from "../../store/useRunsStore";
import { useToastStore } from "../../store/useToastStore";
import { Button } from "../ui/button";

const STATUS_TONE: Record<string, string> = {
  succeeded: "text-auditor",
  failed: "text-fault",
  running: "text-worker",
  queued: "text-zinc-400",
  awaiting_approval: "text-planner",
  cancelling: "text-zinc-400",
  cancelled: "text-zinc-400",
};

export function runDuration(run: RunSummary, now = Date.now()): string {
  if (run.started_at === null) return "–";
  const start = Date.parse(run.started_at);
  const end = run.finished_at === null ? now : Date.parse(run.finished_at);
  return Number.isNaN(start) || Number.isNaN(end) ? "–" : formatDuration(end - start);
}

/** Run history on the left, the selected run's report on the right. Everything is plain text. */
export function RunsPanel() {
  const runs = useRunsStore((s) => s.runs);
  const selectedId = useRunsStore((s) => s.selectedId);
  const select = useRunsStore((s) => s.select);
  const markSeen = useRunsStore((s) => s.markFailuresSeen);
  const push = useToastStore((s) => s.push);
  const [report, setReport] = useState<RunReport | null>(null);
  const [reportError, setReportError] = useState(false);

  const selected = runs.find((r) => r.id === selectedId) ?? null;
  const finished = selected !== null && ["succeeded", "failed", "cancelled"].includes(selected.status);

  // Looking at the tab counts as having seen the failures.
  useEffect(() => markSeen(), [markSeen, runs]);

  useEffect(() => {
    setReport(null);
    setReportError(false);
    if (selected === null || !finished) return;
    let live = true;
    ipc
      .runReport(selected.id)
      .then((r) => live && setReport(r))
      .catch(() => live && setReportError(true));
    return () => {
      live = false;
    };
  }, [selected?.id, finished]); // keyed on the id and finish state on purpose: a poll replaces `selected` every 2 s

  const retry = async (run: RunSummary) => {
    try {
      const handle = await ipc.spawnSubagent({ skill_id: run.skill_id, input: run.input });
      push({ tone: "info", text: `Retrying ${run.skill_id} (${handle.run_id.slice(0, 8)})` });
    } catch {
      push({ tone: "fail", text: `Could not retry ${run.skill_id}` });
    }
  };

  if (runs.length === 0) {
    return (
      <div className="flex h-full items-center justify-center p-4 text-center text-xs text-zinc-400">
        No runs yet. Use Run in the top bar to start one.
      </div>
    );
  }

  return (
    <div className="grid h-full grid-cols-[minmax(16rem,2fr)_3fr]">
      <ul className="overflow-auto border-r border-line" aria-label="Runs">
        {runs.map((r) => (
          <li key={r.id}>
            <button
              onClick={() => select(r.id)}
              aria-current={r.id === selectedId}
              className={cn(
                "flex w-full items-center gap-2 border-b border-line/50 px-3 py-1.5 text-left text-xs hover:bg-zinc-800",
                r.id === selectedId && "bg-zinc-800",
              )}
            >
              <span className={cn("w-20 shrink-0 font-mono", STATUS_TONE[r.status] ?? "text-zinc-400")}>{r.status.replaceAll("_", " ")}</span>
              <span className="min-w-0 flex-1 truncate">{r.skill_id}</span>
              <span className="font-mono text-zinc-400">{runDuration(r)}</span>
            </button>
          </li>
        ))}
      </ul>

      <div className="min-h-0 overflow-auto p-3 text-xs" aria-label="Run report">
        {selected === null && <p className="text-zinc-400">Select a run to see its report.</p>}
        {selected !== null && (
          <>
            <div className="mb-2 flex items-center justify-between gap-2">
              <span className="font-mono text-zinc-300">
                {selected.skill_id} · {selected.id.slice(0, 8)}
              </span>
              {selected.status === "failed" && (
                <Button size="sm" onClick={() => void retry(selected)} aria-label="Retry run">
                  <RotateCcw size={12} /> Retry
                </Button>
              )}
            </div>
            {selected.status === "failed" && (
              <p role="alert" className="mb-2 text-fault">
                Failed: {reasonText(selected.error_type)}
              </p>
            )}
            {!finished && <p className="text-zinc-400">Still {selected.status.replaceAll("_", " ")}. The report appears when it finishes.</p>}
            {reportError && <p className="text-fault">Could not load the report.</p>}
            {finished && report !== null && report.text === null && selected.status !== "failed" && (
              <p className="text-zinc-400">This run left no report.</p>
            )}
            {report?.text != null && (
              <pre className="whitespace-pre-wrap break-words font-mono text-[12px] leading-relaxed" data-testid="run-report">
                {report.text}
                {report.truncated && "\n\n[report truncated]"}
              </pre>
            )}
          </>
        )}
      </div>
    </div>
  );
}
