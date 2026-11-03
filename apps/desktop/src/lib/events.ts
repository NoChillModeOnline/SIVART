import { useAgentStore } from "../store/useAgentStore";
import { usePipelineStore } from "../store/usePipelineStore";
import { useToolStore } from "../store/useToolStore";
import { pushChunk } from "../store/useTerminalStore";
import { STAGES } from "./types";
import type { McpServerStatusEvent, StateTransitionEvent, StdoutEvent } from "./types";

/** Pure reducers from IPC payloads into stores. Shared by the Tauri listeners and the demo feed. */

export function onStdout(event: StdoutEvent): void {
  pushChunk({ stream: event.stream, text: event.text });
}

export function onStateTransition(event: StateTransitionEvent): void {
  const agent = useAgentStore.getState();
  const stage = event.stage;
  if (stage !== null && STAGES.includes(stage)) {
    // Earlier stages are done once a later one starts.
    if (event.status === "running") {
      for (const earlier of STAGES.slice(0, STAGES.indexOf(stage))) {
        usePipelineStore.getState().setStatus(earlier, "completed");
      }
      agent.setStage(stage);
      agent.pushCheckpoint(`${stage} started`);
    }
    usePipelineStore.getState().setStatus(stage, event.status);
  }
  const known = agent.subAgents[event.run_id];
  if (known !== undefined && (event.status === "completed" || event.status === "failed")) {
    agent.upsertSubAgent({ ...known, status: event.status, progress: event.status === "completed" ? 1 : known.progress });
  }
}

export function onMcpStatus(event: McpServerStatusEvent): void {
  useToolStore.getState().setServer(event);
}
