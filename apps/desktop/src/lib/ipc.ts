import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { useSystemStore } from "../store/useSystemStore";
import { demoIpc } from "./demo";
import {
  onApiHealth,
  onApprovalsPending,
  onApprovalsState,
  onMcpStatus,
  onRunList,
  onRunListState,
  onStateTransition,
  onStage,
  onStdout,
  onWorkerState,
} from "./events";
import {
  arrayOf,
  isAgentHandle,
  isCalendarAccounts,
  isCalendarEnabled,
  isCalendarMonth,
  isWorkOrderDetail,
  isWorkOrderList,
  isLocalModels,
  isCalendarList,
  isContextManifest,
  isEnvStatus,
  isApprovalsState,
  isHealthEvent,
  isMcpStatus,
  isCalendarProviders,
  isPendingApproval,
  isRunListState,
  isRunReport,
  isRunSummary,
  isStateTransition,
  isString,
  isStageEvent,
  isStdoutEvent,
  isStringArray,
  isMonthRefresh,
  isSystemStats,
  isWorkerState,
  verified,
  type Guard,
} from "./guards";
import type {
  AgentHandle,
  AgentTask,
  CalendarAccounts,
  CalendarEnabled,
  CalendarMonth,
  WorkOrderAction,
  WorkOrderDetail,
  WorkOrderSummary,
  LocalModel,
  LocalModels,
  Stage,
  CalendarList,
  ContextManifest,
  EnvStatus,
  CalendarProviders,
  RunReport,
  MonthRefresh,
} from "./types";

export const isTauri = (): boolean => typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

/** A command whose answer is checked against `guard`: a wrong shape rejects with "bad_response". */
async function call<T>(guard: Guard<T>, command: string, args?: Record<string, unknown>): Promise<T> {
  return verified(guard, await invoke<unknown>(command, args));
}

/** A command that answers nothing. */
const callVoid = async (command: string, args?: Record<string, unknown>): Promise<void> => {
  await invoke<unknown>(command, args);
};

/** The Rust commands. Rust errors arrive as short reason codes; every answer is validated. */
const tauriIpc = {
  /** Sends the owner token once; the Rust side keeps only the session cookie in memory. */
  connect: (token: string): Promise<void> => callVoid("connect", { token }),

  /** Whether .env offers OWNER_API_TOKEN, and which file. Never the token. */
  envStatus: (): Promise<EnvStatus> => call(isEnvStatus, "env_status"),

  /** Signs in with OWNER_API_TOKEN read from .env by the Rust side; the token never reaches the page. */
  connectFromEnv: (): Promise<void> => callVoid("connect_from_env"),

  spawnSubagent: (taskSpec: AgentTask): Promise<AgentHandle> => call(isAgentHandle, "spawn_subagent", { taskSpec }),

  haltAllAgents: (): Promise<void> => callVoid("halt_all_agents"),

  /** Folders the API lets skills read (its REPO_ROOTS). */
  apiRoots: (): Promise<string[]> => call(isStringArray, "api_roots"),

  /**
   * One push-to-talk recording to text, through the API's local speech-to-text. The audio goes to the
   * Rust side as raw bytes and on to the local API; the words come back as plain, untrusted text.
   */
  transcribeAudio: async (audio: Uint8Array, mediaType: string): Promise<string> =>
    verified(isString, await invoke<unknown>("transcribe_audio", audio, { headers: { "Content-Type": mediaType } })),

  /**
   * Report text to natural-sounding WAV audio, made by the local speech server through the API. The
   * text is only spoken. Rejects with a reason code ("voice_off" when no server is configured).
   */
  speakText: async (text: string): Promise<ArrayBuffer> => {
    const bytes = await invoke<unknown>("speak_text", { text });
    if (!(bytes instanceof ArrayBuffer) || bytes.byteLength === 0) throw "bad_response";
    return bytes;
  },

  /** A finished run's text report, or null text when it left none. */
  runReport: (runId: string): Promise<RunReport> => call(isRunReport, "run_report", { runId }),

  /** Folders the desktop may read (SIVART_APPROVED_ROOTS); empty if unset. */
  approvedRoots: (): Promise<string[]> => call(isStringArray, "approved_roots"),

  readProjectContext: (path: string): Promise<ContextManifest> =>
    call(isContextManifest, "read_project_context", { path }),

  /** Drops the local connection and stops polling; runs and the server session are untouched. */
  disconnect: (): Promise<void> => callVoid("disconnect"),

  /** Tray icon dot and tooltip: idle, running, approval or failed. */
  setTrayStatus: (state: string): Promise<void> => callVoid("set_tray_status", { state }),

  /** Cancels every run, ends all sessions server-side and drops the local connection. */
  emergencyHalt: (): Promise<void> => callVoid("emergency_halt"),

  decideApproval: (id: string, approve: boolean): Promise<void> => callVoid("decide_approval", { id, approve }),

  /** Models found on this computer, the owner's pick and whether OLLAMA_MODEL pins one. */
  localModels: (): Promise<LocalModels> => call(isLocalModels, "list_local_models"),

  chooseLocalModel: (pick: LocalModel, stage?: Stage): Promise<LocalModels> =>
    call(isLocalModels, "choose_local_model", { runtime: pick.runtime, model: pick.model, stage }),

  /** Back to automatic: the first Ollama model. */
  clearLocalModel: (stage?: Stage): Promise<LocalModels> => call(isLocalModels, "clear_local_model", { stage }),

  // ---- Integrations. There is deliberately no sign-in command: adding a Microsoft account happens
  // in the web app, so this app never opens Microsoft's address or any other program. ----

  /** Outlook setup state: setup steps, callback listener, token cache. No events, no tokens. */
  integrationsStatus: (): Promise<CalendarProviders> => call(isCalendarProviders, "integrations_status"),

  calendarAccounts: (): Promise<CalendarAccounts> => call(isCalendarAccounts, "calendar_accounts"),

  calendarList: (accountId: string): Promise<CalendarList> => call(isCalendarList, "calendar_list", { accountId }),

  /** One account's stored month ("YYYY-MM"); the API refreshes a stale one itself. */
  calendarMonth: (month: string, accountId: string): Promise<CalendarMonth> =>
    call(isCalendarMonth, "calendar_month", { month, accountId }),

  workOrders: (): Promise<WorkOrderSummary[]> => call(isWorkOrderList, "work_orders"),

  workOrder: (id: string): Promise<WorkOrderDetail> => call(isWorkOrderDetail, "work_order", { id }),

  /** Execute, cancel or reconcile; the server decides if it is allowed and answers with the new state. */
  workOrderAction: (id: string, action: WorkOrderAction): Promise<WorkOrderDetail> =>
    call(isWorkOrderDetail, "work_order_action", { id, action }),

  setCalendarEnabled: (accountId: string, calendarId: string, enabled: boolean): Promise<CalendarEnabled> =>
    call(isCalendarEnabled, "set_calendar_enabled", { accountId, calendarId, enabled }),

  /** Refresh one account's month. The key is made fresh per press so a retried press is one fetch. */
  refreshCalendarAccount: (accountId: string, month: string, idempotencyKey: string): Promise<MonthRefresh> =>
    call(isMonthRefresh, "refresh_calendar_account", { accountId, month, idempotencyKey }),

  removeCalendarAccount: (accountId: string): Promise<void> => callVoid("remove_calendar_account", { accountId }),

  createDemoAccount: (label: string, idempotencyKey: string): Promise<void> =>
    callVoid("create_demo_account", { label, idempotencyKey }),

  /** The API address this app is connected to, to say where the web app lives. */
  apiBaseUrl: (): Promise<string> => call(isString, "api_base_url"),
};

type Ipc = typeof tauriIpc;

/**
 * Wrappers over the Rust commands. Outside Tauri (plain `vite dev`, tests) each call falls back to
 * the harmless demo answers in `demoIpc`. The choice is made per call, not at import, because tests
 * toggle `__TAURI_INTERNALS__` after import. Callers look methods up as `ipc.x` so they can be spied on.
 */
export const ipc = Object.fromEntries(
  (Object.keys(tauriIpc) as (keyof Ipc)[]).map((key) => [
    key,
    (...args: unknown[]) => ((isTauri() ? tauriIpc : demoIpc)[key] as (...a: unknown[]) => unknown)(...args),
  ]),
) as Ipc;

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
    on("agent://stage", isStageEvent, onStage),
    on("agent://state-transition", isStateTransition, onStateTransition),
    on("mcp://server-status", isMcpStatus, onMcpStatus),
    on("api://health", isHealthEvent, (p) => onApiHealth(p.state)),
    on("run://list", arrayOf(isRunSummary), onRunList),
    on("run://list-state", isRunListState, (p) => onRunListState(p.reason)),
    on("worker://state", isWorkerState, (p) => onWorkerState(p.state, p.reason)),
    on("approval://state", isApprovalsState, (p) => onApprovalsState(p.reason)),
    on("approval://pending", arrayOf(isPendingApproval), onApprovalsPending),
    on("system://stats", isSystemStats, (p) => useSystemStore.getState().pushStats(p)),
  ]);
  return () => unlisteners.forEach((u) => u());
}
