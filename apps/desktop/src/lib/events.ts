import { useAgentStore } from "../store/useAgentStore";
import { usePipelineStore } from "../store/usePipelineStore";
import { useToolStore } from "../store/useToolStore";
import { pushChunk } from "../store/useTerminalStore";
import { STAGES } from "./types";
import { useApprovalStore } from "../store/useApprovalStore";
import { useConnectionStore } from "../store/useConnectionStore";
import { useRunsStore } from "../store/useRunsStore";
import { useSystemStore } from "../store/useSystemStore";
import { ipc } from "./ipc";
import { refreshProject } from "./project";
import { signInWithRetry } from "./session";
import { useToastStore } from "../store/useToastStore";
import { useUiStore } from "../store/useUiStore";
import { reasonText } from "./reasons";
import "./stages"; // draws the pipeline from the run list as soon as events can arrive
import type {
  McpServerStatusEvent,
  PendingApproval,
  RunSummary,
  StageEvent,
  StateTransitionEvent,
  StdoutEvent,
  WorkerState,
} from "./types";

/** Pure reducers from IPC payloads into stores. Shared by the Tauri listeners and the demo feed. */

export function onStdout(event: StdoutEvent): void {
  pushChunk({ run_id: event.run_id, stream: event.stream, text: event.text });
}

export function onStage(event: StageEvent): void {
  useRunsStore.getState().report(event);
}

export function onStateTransition(event: StateTransitionEvent): void {
  const agent = useAgentStore.getState();
  const pipeline = usePipelineStore.getState();
  const stage = event.stage;
  // The pipeline's stage colours are drawn from the run list (`applyDag`), one run at a time, so a
  // transition no longer paints stages itself: that accumulated colour across runs and made a
  // finished run's stages show on the next one.
  if (stage !== null && STAGES.includes(stage) && event.status === "running") {
    agent.setStage(stage);
    agent.pushCheckpoint(`${stage} started`);
  }

  // A run that is only waiting for a worker is not running: it is no sub-agent card and no worker
  // thread until a worker takes it (its next transition is `running`).
  if (event.status === "queued") return;

  // Track the run as a sub-agent card, also when the UI first hears of it mid-flight.
  const known = agent.subAgents[event.run_id];
  const status = event.status === "completed" ? "completed" : event.status === "failed" ? "failed" : "running";
  agent.upsertSubAgent({
    runId: event.run_id,
    task: known?.task ?? event.skill_id ?? "run",
    startedAt: known?.startedAt ?? Date.now(),
    pid: known?.pid ?? null,
    progress: status === "completed" ? 1 : (known?.progress ?? 0),
    status,
  });
  pipeline.patchNode("WORKER", {
    threads: Object.values(useAgentStore.getState().subAgents)
      .filter((a) => a.status === "running")
      .map((a) => ({ id: a.runId, label: a.task, progress: a.progress })),
  });
}

/**
 * How the API is answering. A restart makes it unreachable for a while: keep the session and let
 * the poller retry. An unauthorized answer means the session is gone (restart revokes cookies, or
 * a sign-out elsewhere): stop polling and ask for the token again. The token is never kept.
 */
export function onApiHealth(state: string): void {
  const conn = useConnectionStore.getState();
  const toasts = useToastStore.getState();
  if (conn.status === "disconnected" || conn.status === "connecting") return;
  if (state === "ok") {
    if (conn.status === "reconnecting") {
      conn.setStatus("connected");
      toasts.push({ tone: "ok", text: "Reconnected to the API." });
      void refreshProject();
    }
  } else if (state === "unreachable") {
    if (conn.status === "connected") {
      conn.setStatus("reconnecting");
      toasts.push({ tone: "info", text: "The API is not answering. Retrying automatically." });
    }
  } else if (state === "unauthorized") {
    // The session is gone (a restart revokes cookies). Stop polling, then sign in again from .env if
    // it has a token; only ask the owner when it does not or that fails.
    const askForToken = () => {
      conn.setStatus("disconnected", "session_expired");
      conn.setDialogOpen(true);
      toasts.push({ tone: "fail", text: "Signed out: the session ended. Sign in again." });
    };
    void ipc
      .disconnect()
      .catch(() => undefined)
      .then(async () => {
        if (!conn.envHasToken) return askForToken();
        if (useConnectionStore.getState().status === "disconnected") return; // halted meanwhile
        const code = await signInWithRetry();
        if (code === null) {
          toasts.push({ tone: "info", text: "Session renewed from .env." });
        } else if (code !== "stopped") {
          askForToken();
        }
      });
  }
}

const FINISHED =["succeeded", "failed", "cancelled"];

/**
 * The Runs list. The first list after connecting is history and raises nothing; after that, any
 * run reaching a finished state (including one that finished between polls) gets a toast, and
 * failures also count toward the top-bar badge until the Runs tab is opened.
 */
export function onRunList(list: RunSummary[]): void {
  const runs = useRunsStore.getState();
  const before = new Map(runs.runs.map((r) => [r.id, r.status]));
  const firstList = !runs.loaded;
  runs.setRuns(list);
  if (firstList) return;
  const toasts = useToastStore.getState();
  const open = (id: string) => () => {
    useUiStore.getState().setBottomTab("runs");
    useRunsStore.getState().select(id);
  };
  for (const r of list) {
    if (!FINISHED.includes(r.status) || before.get(r.id) === r.status) continue;
    if (r.status === "failed") {
      runs.addUnseenFailure(r.id);
      toasts.push({ tone: "fail", text: `${r.skill_id} failed: ${reasonText(r.error_type)}`, actionLabel: "View", onAction: open(r.id) });
    } else if (r.status === "succeeded") {
      toasts.push({ tone: "ok", text: `${r.skill_id} finished`, actionLabel: "View report", onAction: open(r.id) });
    } else {
      toasts.push({ tone: "info", text: `${r.skill_id} cancelled` });
    }
  }
}

/** The approvals poll failed (reason code) or recovered (null). Shown, never hidden as "no approvals". */
export function onApprovalsState(reason: string | null): void {
  useApprovalStore.getState().setUnavailable(reason);
}

/** Approval requests from the API become queue items; their arguments are already redacted. */
export function onApprovalsPending(list: PendingApproval[]): void {
  useApprovalStore.getState().setPending(
    list.map((p) => ({
      id: p.id,
      kind: "tool" as const,
      // The API does not report a risk tier. External effects can never be allowlisted, so grade
      // every real request critical: it always prompts and can never be bypassed.
      risk: "critical" as const,
      title: p.tool,
      body: JSON.stringify(p.arguments, null, 2),
      hidden: p.hidden_fields,
      expiresAt: p.expires_at,
    })),
  );
}

export function onMcpStatus(event: McpServerStatusEvent): void {
  useToolStore.getState().setServer(event);
}

/**
 * Whether a worker is running. Only a worker moves a run out of `queued`, so with none a run waits
 * for ever. `unknown` carries the reason code; it is shown quietly and is never treated as "absent".
 */
export function onWorkerState(state: WorkerState, reason: string | null): void {
  useSystemStore.getState().setWorker(state, reason);
}

/** The run-list poll failed (reason code) or recovered (null). The last good list stays on screen. */
export function onRunListState(reason: string | null): void {
  useRunsStore.getState().setListError(reason);
}
