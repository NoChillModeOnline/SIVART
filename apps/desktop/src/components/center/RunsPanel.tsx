import { ListChecks, RotateCcw, Square, Volume2 } from "lucide-react";
import { EmptyState } from "../ui/empty-state";
import { useEffect, useState } from "react";
import { ipc } from "../../lib/ipc";
import { reasonText } from "../../lib/reasons";
import type { RunReport, RunSummary } from "../../lib/types";
import { cn, formatDuration } from "../../lib/utils";
import { useRunsStore } from "../../store/useRunsStore";
import { useToastStore } from "../../store/useToastStore";
import { speakNatural, speechSupported, stopSpeaking, useVoiceStore } from "../../lib/speech";
import { Button } from "../ui/button";
import { WorkerBanner } from "../WorkerBanner";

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
  const listError = useRunsStore((s) => s.listError);
  const push = useToastStore((s) => s.push);
  const [report, setReport] = useState<RunReport | null>(null);
  const [reportError, setReportError] = useState(false);
  const speaking = useVoiceStore((s) => s.speaking);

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

  // Reading aloud stops when you pick another run or leave the tab.
  useEffect(() => stopSpeaking, [selected?.id]);
  // With "read reports aloud" on, a report is spoken once, as it arrives.
  useEffect(() => {
    if (report?.text != null && useVoiceStore.getState().autoRead) void speakNatural(report.text);
  }, [report]);

  const retry = async (run: RunSummary) => {
    try {
      const handle = await ipc.spawnSubagent({ skill_id: run.skill_id, input: run.input });
      push({ tone: "info", text: `Retrying ${run.skill_id} (${handle.run_id.slice(0, 8)})` });
    } catch {
      push({ tone: "fail", text: `Could not retry ${run.skill_id}` });
    }
  };

  // A failed refresh keeps the last list on screen and says so; it is never shown as "no runs".
  const notice =
    listError === null ? null : runs.length === 0 ? (
      <p role="status" className="px-3 py-1.5 text-xs text-fault">
        Could not load the runs: {reasonText(listError)}. It retries by itself.
      </p>
    ) : (
      <p role="status" className="border-b border-line px-3 py-1 text-[11px] text-planner">
        Run list not refreshed: {reasonText(listError)}. Showing the last list.
      </p>
    );

  if (runs.length === 0) {
    return (
      <div className="flex h-full flex-col">
        <WorkerBanner />
        {notice ?? <EmptyState icon={ListChecks}>No runs yet. Use Run in the top bar to start one.</EmptyState>}
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col">
      <WorkerBanner />
      {notice}
      <div className="grid min-h-0 flex-1 grid-cols-[minmax(16rem,2fr)_3fr]">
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
              {report?.text != null && speechSupported() && (
                <Button
                  size="sm"
                  className="ml-auto"
                  aria-label={speaking ? "Stop reading" : "Read report aloud"}
                  onClick={() => (speaking ? stopSpeaking() : void speakNatural(report.text ?? ""))}
                >
                  {speaking ? <Square size={12} /> : <Volume2 size={12} />} {speaking ? "Stop" : "Speak"}
                </Button>
              )}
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
    </div>
  );
}
