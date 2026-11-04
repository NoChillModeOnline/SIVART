import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { useSystemStore } from "../store/useSystemStore";
import {
  onApiHealth,
  onApprovalsPending,
  onMcpStatus,
  onRunList,
  onStateTransition,
  onStdout,
} from "./events";
import {
  arrayOf,
  isAgentHandle,
  isContextManifest,
  isEnvStatus,
  isHealthEvent,
  isMcpStatus,
  isPendingApproval,
  isRunReport,
  isRunSummary,
  isStateTransition,
  isString,
  isStdoutEvent,
  isStringArray,
  isSystemStats,
  verified,
  type Guard,
} from "./guards";
import type { AgentHandle, AgentTask, ContextManifest, EnvStatus, RunReport } from "./types";

export const isTauri = (): boolean => typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

/** A command whose answer is checked against `guard`: a wrong shape rejects with "bad_response". */
async function call<T>(guard: Guard<T>, command: string, args?: Record<string, unknown>): Promise<T> {
  return verified(guard, await invoke<unknown>(command, args));
}

/** A command that answers nothing. */
const callVoid = async (command: string, args?: Record<string, unknown>): Promise<void> => {
  await invoke<unknown>(command, args);
};

/**
 * Wrappers over the Rust commands. Outside Tauri (plain `vite dev`, tests) they fall back to
 * harmless demo answers so the UI is usable and testable without the native shell. Rust errors
 * arrive as short reason codes; nothing here renders raw error text. Every answer is validated.
 */
export const ipc = {
  /** Sends the owner token once; the Rust side keeps only the session cookie in memory. */
  connect: (token: string): Promise<void> =>
    isTauri() ? callVoid("connect", { token }) : Promise.resolve(),

  /** Whether .env offers OWNER_API_TOKEN, and which file. Never the token. */
  envStatus: (): Promise<EnvStatus> =>
    isTauri() ? call(isEnvStatus, "env_status") : Promise.resolve({ found: false, has_token: false, path: null }),

  /** Signs in with OWNER_API_TOKEN read from .env by the Rust side; the token never reaches the page. */
  connectFromEnv: (): Promise<void> => (isTauri() ? callVoid("connect_from_env") : Promise.resolve()),

  spawnSubagent: (taskSpec: AgentTask): Promise<AgentHandle> =>
    isTauri()
      ? call(isAgentHandle, "spawn_subagent", { taskSpec })
      : Promise.resolve({ run_id: crypto.randomUUID(), status: "queued" }),

  haltAllAgents: (): Promise<void> => (isTauri() ? callVoid("halt_all_agents") : Promise.resolve()),

  /** Folders the API lets skills read (its REPO_ROOTS). */
  apiRoots: (): Promise<string[]> =>
    isTauri() ? call(isStringArray, "api_roots") : Promise.resolve(["/workspace/demo"]),

  /**
   * One push-to-talk recording to text, through the API's local speech-to-text. The audio goes to the
   * Rust side as raw bytes and on to the local API; the words come back as plain, untrusted text.
   */
  transcribeAudio: async (audio: Uint8Array, mediaType: string): Promise<string> =>
    isTauri()
      ? verified(isString, await invoke<unknown>("transcribe_audio", audio, { headers: { "Content-Type": mediaType } }))
      : "demo transcript",

  /**
   * Report text to natural-sounding MP3 audio, made by the local speech server through the API. The
   * text is only spoken. Rejects with a reason code ("voice_off" when no server is configured).
   */
  speakText: async (text: string): Promise<ArrayBuffer> => {
    if (!isTauri()) throw "voice_off";
    const bytes = await invoke<unknown>("speak_text", { text });
    if (!(bytes instanceof ArrayBuffer) || bytes.byteLength === 0) throw "bad_response";
    return bytes;
  },

  /** A finished run's text report, or null text when it left none. */
  runReport: (runId: string): Promise<RunReport> =>
    isTauri()
      ? call(isRunReport, "run_report", { runId })
      : Promise.resolve({ text: "# Demo report\n\nNo API connected.", truncated: false }),

  /** Folders the desktop may read (SIVART_APPROVED_ROOTS); empty if unset. */
  approvedRoots: (): Promise<string[]> =>
    isTauri() ? call(isStringArray, "approved_roots") : Promise.resolve(["/workspace/demo"]),

  readProjectContext: (path: string): Promise<ContextManifest> =>
    isTauri()
      ? call(isContextManifest, "read_project_context", { path })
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
  disconnect: (): Promise<void> => (isTauri() ? callVoid("disconnect") : Promise.resolve()),

  /** Tray icon dot and tooltip: idle, running, approval or failed. */
  setTrayStatus: (state: string): Promise<void> =>
    isTauri() ? callVoid("set_tray_status", { state }) : Promise.resolve(),

  /** Cancels every run, ends all sessions server-side and drops the local connection. */
  emergencyHalt: (): Promise<void> => (isTauri() ? callVoid("emergency_halt") : Promise.resolve()),

  /** Always refused by the backend: patches reach disk only through an approved run. */
  applyFilePatch: async (patch: string): Promise<boolean> =>
    isTauri() ? verified(isBooleanValue, await invoke<unknown>("apply_file_patch", { patch })) : false,

  decideApproval: (id: string, approve: boolean): Promise<void> =>
    isTauri() ? callVoid("decide_approval", { id, approve }) : Promise.resolve(),
};

function isBooleanValue(x: unknown): x is boolean {
  return typeof x === "boolean";
}

/** Payloads that failed validation and were dropped, per channel. Exposed for tests and debugging. */
export const droppedPayloads: Record<string, number> = {};

/** Listen on a channel, passing only payloads that pass `guard`. A malformed one is counted and dropped. */
function on<T>(channel: string, guard: Guard<T>, handler: (payload: T) => void) {
  return listen<unknown>(channel, (event) => {
    if (guard(event.payload)) handler(event.payload);
    else droppedPayloads[channel] = (droppedPayloads[channel] ?? 0) + 1;
  });
}

/** Bind every event channel. Returns an unlisten function. */
export async function bindEvents(): Promise<() => void> {
  if (!isTauri()) return () => undefined;
  const unlisteners = await Promise.all([
    on("agent://stdout", isStdoutEvent, onStdout),
    on("agent://state-transition", isStateTransition, onStateTransition),
    on("mcp://server-status", isMcpStatus, onMcpStatus),
    on("api://health", isHealthEvent, (p) => onApiHealth(p.state)),
    on("run://list", arrayOf(isRunSummary), onRunList),
    on("approval://pending", arrayOf(isPendingApproval), onApprovalsPending),
    on("system://stats", isSystemStats, (p) => useSystemStore.getState().pushStats(p)),
  ]);
  return () => unlisteners.forEach((u) => u());
}
