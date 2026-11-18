import { api } from "../lib/api";
import { usePoll } from "../lib/usePoll";
import { Badge } from "./ui/badge";
import { Notice } from "./ui/card";

/** The documented command that starts the one worker. Shown to copy, never run by the page. */
export const WORKER_COMMAND = "uv run python -m apps.worker.main --serve";

const WAIT_TEXT = `No worker is running, so runs will wait. Start it with ${WORKER_COMMAND}`;

/**
 * Whether a worker is running, from the same `GET /status` the provider chip reads. Only a worker
 * moves a run out of `queued`. If the API could not say, or the status cannot be read, this says
 * "unknown" and never "not running": that would send the owner to start something they may have.
 */
export function WorkerChip() {
  const { data } = usePoll(api.status, 20_000);
  if (data === null) return <Badge>Worker: unknown</Badge>;
  if (data.worker === "running") return <Badge tone="ok">Worker: running</Badge>;
  if (data.worker === "absent") {
    return (
      <Badge tone="warn" title={WAIT_TEXT}>
        Worker: not running
      </Badge>
    );
  }
  return <Badge>Worker: unknown</Badge>;
}

/** Shown on the Runs page when a run is waiting and no worker is running; silent otherwise. */
export function WorkerNotice() {
  const { data } = usePoll(api.status, 20_000);
  if (data === null || data.worker !== "absent") return null;
  return (
    <Notice tone="warn">
      No worker running: runs will wait. Start it with{" "}
      <code className="rounded bg-panel-2 px-1 font-mono">{WORKER_COMMAND}</code>
    </Notice>
  );
}
