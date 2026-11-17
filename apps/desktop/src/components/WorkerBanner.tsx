import { reasonText } from "../lib/reasons";
import { useSystemStore } from "../store/useSystemStore";

/** The documented command that starts the one worker. Shown to copy, never run by the app. */
export const WORKER_COMMAND = "uv run python -m apps.worker.main --serve";

/**
 * Only a worker moves a run out of `queued`, so with none running a run waits for ever and the
 * pipeline looks stuck. This says so. If the API could not say (`unknown`), it says that quietly
 * instead: advising the owner to start a worker they may already have would be a guess.
 */
export function WorkerBanner() {
  const worker = useSystemStore((s) => s.worker);
  if (worker === null || worker.state === "running") return null;
  if (worker.state === "absent") {
    return (
      <p role="status" className="border-b border-line bg-canvas px-3 py-1.5 text-xs text-scanner">
        No worker running: runs will wait. Start it with{" "}
        <code className="rounded bg-pane px-1 font-mono text-zinc-200">{WORKER_COMMAND}</code>
      </p>
    );
  }
  return (
    <p role="status" className="border-b border-line px-3 py-1 text-[11px] text-zinc-500">
      Worker status unknown: {reasonText(worker.reason)}
    </p>
  );
}
