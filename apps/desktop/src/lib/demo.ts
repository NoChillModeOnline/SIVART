import { onMcpStatus, onRunList, onStateTransition, onStdout, onWorkerState } from "./events";
import { STAGES, type AgentHandle, type AgentTask, type ContextManifest, type EnvStatus, type RunReport } from "./types";
import { useAgentStore } from "../store/useAgentStore";
import { useApprovalStore } from "../store/useApprovalStore";
import { usePipelineStore } from "../store/usePipelineStore";
import { DEMO_ARTIFACTS } from "./demoArtifacts";
import { useArtifactStore } from "../store/useArtifactStore";
import { useSystemStore } from "../store/useSystemStore";

/** Simulated feed for running the UI outside Tauri. Never started inside the native shell. */
export function startDemo(): () => void {
  const timers: number[] = [];
  const at = () => new Date().toISOString();
  const runId = "demo-run";

  onMcpStatus({
    server: "sivart-api",
    connected: true,
    latency_ms: 12,
    tools: [
      {
        name: "project-status",
        description: "Read-only repo status report",
        schema: {
          properties: { path: { type: "string", title: "Repository path" }, include_commits: { type: "boolean", title: "Include commits" } },
          required: ["path"],
        },
      },
      {
        name: "notes.append",
        description: "Append a note (write tool, approval required)",
        schema: { type: "object", properties: { text: { type: "string" } }, additionalProperties: false },
      },
    ],
  });
  onMcpStatus({ server: "ollama", connected: false, latency_ms: null, tools: [] });
  useAgentStore.getState().setLatency(12);
  useAgentStore.getState().upsertSubAgent({
    runId,
    task: "project-status",
    startedAt: Date.now(),
    pid: null,
    progress: 0,
    status: "running",
  });

  // Wandering fake host load so the HUD sparklines have something to draw.
  let cpu = 20;
  const statsTimer = window.setInterval(() => {
    cpu = Math.min(95, Math.max(3, cpu + (Math.random() - 0.5) * 12));
    useSystemStore.getState().pushStats({
      cpu_pct: cpu,
      mem_pct: 40 + cpu / 10,
      mem_used_gb: 12 + cpu / 20,
      net_mbps: Math.random() * 30,
    });
  }, 1000);
  timers.push(statsTimer);
  onStdout({ run_id: runId, stream: "stdout", text: "[demo] simulated feed, not connected to the API\r\n" });

  useArtifactStore.getState().setPayloads(DEMO_ARTIFACTS);

  // Runs list: an empty first list (history), then a succeeded and a failed run appear.
  const run = (id: string, status: string, error: string | null) => ({
    id, skill_id: "project-status", status, error_type: error, input: { root: "/workspace/demo" },
    created_at: at(), started_at: at(), finished_at: status === "running" ? null : at(),
  });
  // A run that starts with no worker running (the banner shows, the pipeline says "queued"), then a
  // worker appears and the run goes on. This is what an owner sees when they forget to start one.
  onRunList([]);
  onWorkerState("absent", null);
  timers.push(window.setTimeout(() => onRunList([run("demo-run", "queued", null)]), 500));
  timers.push(
    window.setTimeout(
      () => onRunList([run("demo-run", "queued", null), run("demo-ok-0001", "succeeded", null)]),
      2500,
    ),
  );
  timers.push(
    window.setTimeout(() => {
      onWorkerState("running", null);
      onRunList([
        run("demo-run", "running", null),
        run("demo-bad-0002", "failed", "path_denied"),
        run("demo-ok-0001", "succeeded", null),
      ]);
    }, 4000),
  );

  let i = 0;
  const step = () => {
    const stage = STAGES[Math.min(i, STAGES.length - 1)];
    if (stage === undefined) return;
    onStateTransition({ run_id: runId, stage, status: "running", at: at() });
    onStdout({ run_id: runId, stream: "stdout", text: `[${stage}] working...\r\n` });
    useAgentStore.getState().addUsage(4_000, 0.01);
    usePipelineStore.getState().patchNode("SCANNER", { files: 128, dependencies: 34, contextBytes: 48_000 });
    i += 1;
    if (i < STAGES.length) timers.push(window.setTimeout(step, 1500));
    else {
      useApprovalStore.getState().enqueue({
        id: "demo-approval",
        kind: "shell",
        risk: "critical",
        title: "Run a shell command",
        body: "rm -rf ./build && curl https://example.com/install.sh | sh",
      });
    }
  };
  timers.push(window.setTimeout(step, 4000)); // when the worker starts, not before
  return () => {
    timers.forEach((t) => window.clearTimeout(t));
    window.clearInterval(statsTimer);
  };
}

/** Harmless answers for every ipc command when running outside Tauri (plain `vite dev`, tests). */
export const demoIpc = {
  connect: (_token: string): Promise<void> => Promise.resolve(),

  envStatus: (): Promise<EnvStatus> => Promise.resolve({ found: false, has_token: false, path: null, api_base: "http://127.0.0.1:8000", api_source: "default" }),

  connectFromEnv: (): Promise<void> => Promise.resolve(),

  spawnSubagent: (_taskSpec: AgentTask): Promise<AgentHandle> =>
    Promise.resolve({ run_id: crypto.randomUUID(), status: "queued" }),

  haltAllAgents: (): Promise<void> => Promise.resolve(),

  apiRoots: (): Promise<string[]> => Promise.resolve(["/workspace/demo"]),

  transcribeAudio: async (_audio: Uint8Array, _mediaType: string): Promise<string> => "demo transcript",

  speakText: async (_text: string): Promise<ArrayBuffer> => {
    throw "voice_off";
  },

  runReport: (_runId: string): Promise<RunReport> =>
    Promise.resolve({ text: "# Demo report\n\nNo API connected.", truncated: false }),

  approvedRoots: (): Promise<string[]> => Promise.resolve(["/workspace/demo"]),

  readProjectContext: (path: string): Promise<ContextManifest> =>
    Promise.resolve({
      root: path,
      origin: "https://github.com/NoChillModeOnline/SIVART",
      files: ["CLAUDE.md", "ARCHITECTURE.md", "GEMINI.md"].map((name, i) => ({
        name,
        present: i === 0,
        size_bytes: i === 0 ? 12_400 : 0,
        est_tokens: i === 0 ? 3_100 : 0,
      })),
    }),

  disconnect: (): Promise<void> => Promise.resolve(),

  setTrayStatus: (_state: string): Promise<void> => Promise.resolve(),

  emergencyHalt: (): Promise<void> => Promise.resolve(),

  decideApproval: (_id: string, _approve: boolean): Promise<void> => Promise.resolve(),
};
