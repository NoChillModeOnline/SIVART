import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import {
  onApiHealth,
  onApprovalsPending,
  onMcpStatus,
  onRunList,
  onStateTransition,
  onStdout,
} from "./events";
import type {
  AgentHandle,
  AgentTask,
  ContextManifest,
  EnvStatus,
  McpServerStatusEvent,
  PendingApproval,
  RunReport,
  RunSummary,
  StateTransitionEvent,
  StdoutEvent,
  SystemStatsEvent,
} from "./types";
import { useSystemStore } from "../store/useSystemStore";

export const isTauri = (): boolean => typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

/**
 * Typed wrappers over the Rust commands. Outside Tauri (plain `vite dev`, tests) they fall back to
 * harmless demo answers so the UI is usable and testable without the native shell.
 * Rust errors arrive as short reason codes; nothing here renders raw error text.
 */
export const ipc = {
  /** Sends the owner token once; the Rust side keeps only the session cookie in memory. */
  connect: (token: string): Promise<void> =>
    isTauri() ? invoke<void>("connect", { token }) : Promise.resolve(),

  /** Whether .env offers OWNER_API_TOKEN, and which file. Never the token. */
  envStatus: (): Promise<EnvStatus> =>
    isTauri() ? invoke<EnvStatus>("env_status") : Promise.resolve({ found: false, has_token: false, path: null }),

  /** Signs in with OWNER_API_TOKEN read from .env by the Rust side; the token never reaches the page. */
  connectFromEnv: (): Promise<void> => (isTauri() ? invoke<void>("connect_from_env") : Promise.resolve()),

  spawnSubagent: (taskSpec: AgentTask): Promise<AgentHandle> =>
    isTauri()
      ? invoke<AgentHandle>("spawn_subagent", { taskSpec })
      : Promise.resolve({ run_id: crypto.randomUUID(), status: "queued" }),

  haltAllAgents: (): Promise<void> =>
    isTauri() ? invoke<void>("halt_all_agents") : Promise.resolve(),

  /** Folders the API lets skills read (its REPO_ROOTS). */
  apiRoots: (): Promise<string[]> =>
    isTauri() ? invoke<string[]>("api_roots") : Promise.resolve(["/workspace/demo"]),

  /** A finished run's text report, or null text when it left none. */
  runReport: (runId: string): Promise<RunReport> =>
    isTauri()
      ? invoke<RunReport>("run_report", { runId })
      : Promise.resolve({ text: "# Demo report\n\nNo API connected.", truncated: false }),

  /** Folders the desktop may read (SIVART_APPROVED_ROOTS); empty if unset. */
  approvedRoots: (): Promise<string[]> =>
    isTauri() ? invoke<string[]>("approved_roots") : Promise.resolve(["/workspace/demo"]),

  readProjectContext: (path: string): Promise<ContextManifest> =>
    isTauri()
      ? invoke<ContextManifest>("read_project_context", { path })
      : Promise.resolve({
          root: path,
          origin: "https://github.com/NoChillModeOnline/SIVART",
          files: ["CLAUDE.md", "ARCHITECTURE.md", "GEMINI.md"].map((name, i) => ({
            name,
            present: i === 0,
            size_bytes: i === 0 ? 12_400 : 0,
            est_tokens: i === 0 ? 3_100 : 0,
          })),
        }),

  /** Drops the local connection and stops polling; runs and the server session are untouched. */
  disconnect: (): Promise<void> => (isTauri() ? invoke<void>("disconnect") : Promise.resolve()),

  /** Tray icon dot and tooltip: idle, running, approval or failed. */
  setTrayStatus: (state: string): Promise<void> =>
    isTauri() ? invoke<void>("set_tray_status", { state }) : Promise.resolve(),

  /** Cancels every run, ends all sessions server-side and drops the local connection. */
  emergencyHalt: (): Promise<void> =>
    isTauri() ? invoke<void>("emergency_halt") : Promise.resolve(),

  /** Always refused by the backend: patches reach disk only through an approved run. */
  applyFilePatch: (patch: string): Promise<boolean> =>
    isTauri() ? invoke<boolean>("apply_file_patch", { patch }) : Promise.resolve(false),

  decideApproval: (id: string, approve: boolean): Promise<void> =>
    isTauri() ? invoke<void>("decide_approval", { id, approve }) : Promise.resolve(),
};

/** Bind the three event channels. Returns an unlisten function. */
export async function bindEvents(): Promise<() => void> {
  if (!isTauri()) return () => undefined;
  const unlisteners = await Promise.all([
    listen<StdoutEvent>("agent://stdout", (e) => onStdout(e.payload)),
    listen<StateTransitionEvent>("agent://state-transition", (e) => onStateTransition(e.payload)),
    listen<McpServerStatusEvent>("mcp://server-status", (e) => onMcpStatus(e.payload)),
    listen<{ state: string }>("api://health", (e) => onApiHealth(e.payload.state)),
    listen<RunSummary[]>("run://list", (e) => onRunList(e.payload)),
    listen<PendingApproval[]>("approval://pending", (e) => onApprovalsPending(e.payload)),
    listen<SystemStatsEvent>("system://stats", (e) => useSystemStore.getState().pushStats(e.payload)),
  ]);
  return () => unlisteners.forEach((u) => u());
}
