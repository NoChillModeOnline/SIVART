import { useAgentStore } from "../store/useAgentStore";
import { usePipelineStore } from "../store/usePipelineStore";
import { useToolStore } from "../store/useToolStore";
import { pushChunk } from "../store/useTerminalStore";
import { STAGES } from "./types";
import { useApprovalStore } from "../store/useApprovalStore";
import type { McpServerStatusEvent, PendingApproval, StateTransitionEvent, StdoutEvent } from "./types";

/** Pure reducers from IPC payloads into stores. Shared by the Tauri listeners and the demo feed. */

export function onStdout(event: StdoutEvent): void {
  pushChunk({ stream: event.stream, text: event.text });
}

export function onStateTransition(event: StateTransitionEvent): void {
  const agent = useAgentStore.getState();
  const pipeline = usePipelineStore.getState();
  const stage = event.stage;
  if (stage !== null && STAGES.includes(stage)) {
    // Whatever the new state, every earlier stage has already finished.
    for (const earlier of STAGES.slice(0, STAGES.indexOf(stage))) {
      pipeline.setStatus(earlier, "completed");
    }
    if (event.status === "running") {
      agent.setStage(stage);
      agent.pushCheckpoint(`${stage} started`);
    }
    pipeline.setStatus(stage, event.status);
    // Show why a node failed (a reason code or exception type), clear it otherwise.
    pipeline.patchNode(stage, { note: event.status === "failed" ? (event.detail ?? "failed") : null });
  }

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
    })),
  );
}

export function onMcpStatus(event: McpServerStatusEvent): void {
  useToolStore.getState().setServer(event);
}
