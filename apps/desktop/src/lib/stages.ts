import { usePipelineStore } from "../store/usePipelineStore";
import { useRunsStore } from "../store/useRunsStore";
import { STAGES, type NodeStatus, type RunSummary, type Stage } from "./types";

/**
 * What the pipeline shows for one run, worked out from that run's status alone.
 *
 * The API reports a run's status, not its stages, so this is an approximation and the pane says
 * "derived". Two rules keep it honest: a stage the status cannot tell us about (the Planner: skills
 * do not report planning) is `not_reported`, never `completed` or `running`; and a run that is only
 * `queued` is waiting for a worker, so nothing is shown as running.
 */
export function deriveStages(status: string | null): Record<Stage, NodeStatus> {
  const idle: Record<Stage, NodeStatus> = {
    SCANNER: "idle",
    PLANNER: "idle",
    WORKER: "idle",
    AUDITOR: "idle",
  };
  switch (status) {
    case "queued":
      return { ...idle, SCANNER: "queued", PLANNER: "not_reported" };
    case "running":
    case "cancelling":
      return { SCANNER: "completed", PLANNER: "not_reported", WORKER: "running", AUDITOR: "idle" };
    case "awaiting_approval":
      return {
        SCANNER: "completed",
        PLANNER: "not_reported",
        WORKER: "blocked_for_approval",
        AUDITOR: "idle",
      };
    case "succeeded":
      return { SCANNER: "completed", PLANNER: "not_reported", WORKER: "completed", AUDITOR: "completed" };
    case "failed":
    case "cancelled":
      return { SCANNER: "completed", PLANNER: "not_reported", WORKER: "failed", AUDITOR: "idle" };
    default:
      return idle;
  }
}

/** The run the pipeline follows: the selected one if it is still listed, else the newest. */
export function shownRun(runs: readonly RunSummary[], selectedId: string | null): RunSummary | null {
  return runs.find((r) => r.id === selectedId) ?? runs[0] ?? null;
}

/**
 * Draw the shown run's stages. Every stage is set from scratch each time, so nothing a previous run
 * left behind (a finished run's colours, a failed run's note) can show on the next one.
 */
export function applyDag(): void {
  const { runs, selectedId } = useRunsStore.getState();
  const run = shownRun(runs, selectedId);
  const derived = deriveStages(run?.status ?? null);
  const pipeline = usePipelineStore.getState();
  for (const stage of STAGES) {
    pipeline.setStatus(stage, derived[stage]);
    const failed = run !== null && (run.status === "failed" || run.status === "cancelled");
    const note =
      stage === "WORKER" && failed ? (run.status === "cancelled" ? "cancelled" : (run.error_type ?? "failed")) : null;
    pipeline.patchNode(stage, { note });
  }
}

// Redraw whenever the run list or the selection changes (not on unrelated store changes).
let previous = useRunsStore.getState();
useRunsStore.subscribe((state) => {
  if (state.runs !== previous.runs || state.selectedId !== previous.selectedId) applyDag();
  previous = state;
});
