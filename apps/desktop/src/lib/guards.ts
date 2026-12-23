import { STAGES, WORK_ORDER_STATUSES } from "./types";
import type {
  AgentHandle,
  CalendarAccount,
  CalendarAccounts,
  CalendarEnabled,
  CalendarMonth,
  MonthEvent,
  WorkOrderDetail,
  WorkOrderEventView,
  WorkOrderStatus,
  WorkOrderSummary,
  LocalModel,
  LocalModels,
  CalendarInfo,
  CalendarList,
  CalendarProviders,
  ContextManifest,
  EnvStatus,
  FetchSummary,
  McpServerStatusEvent,
  McpTool,
  MonthRefresh,
  NodeStatus,
  PendingApproval,
  ProviderInfo,
  RunListStateEvent,
  RunReport,
  RunSummary,
  StateTransitionEvent,
  StageEvent,
  StdoutEvent,
  SystemStatsEvent,
  WorkerStateEvent,
} from "./types";

/**
 * Runtime checks for everything that crosses the Rust boundary. `invoke<T>` and `listen<T>` only
 * assert a type; these verify it, so a malformed payload is dropped (events) or rejected (commands)
 * instead of flowing into the stores. Each guard checks only the fields the UI reads.
 */

export type Guard<T> = (value: unknown) => value is T;

export const isRecord = (x: unknown): x is Record<string, unknown> =>
  typeof x === "object" && x !== null && !Array.isArray(x);

export const isString = (x: unknown): x is string => typeof x === "string";
const isNumber = (x: unknown): x is number => typeof x === "number" && Number.isFinite(x);
const isBoolean = (x: unknown): x is boolean => typeof x === "boolean";
const isStringOrNull = (x: unknown): x is string | null => x === null || isString(x);
const isOptional = <T>(guard: Guard<T>) => (x: unknown): x is T | undefined | null =>
  x === undefined || x === null || guard(x);

export const arrayOf =
  <T>(guard: Guard<T>): Guard<T[]> =>
  (x): x is T[] =>
    Array.isArray(x) && x.every(guard);

// Every status a transition event may carry. `queued` is sent by the Rust side for a run waiting for a
// worker; a status missing here would make the guard drop the event silently.
const NODE_STATUSES: readonly NodeStatus[] = [
  "idle",
  "queued",
  "running",
  "blocked_for_approval",
  "completed",
  "failed",
  "not_reported",
  "not_run",
];

export const isStdoutEvent: Guard<StdoutEvent> = (x): x is StdoutEvent =>
  isRecord(x) && isString(x.run_id) && (x.stream === "stdout" || x.stream === "stderr") && isString(x.text);

export const isStateTransition: Guard<StateTransitionEvent> = (x): x is StateTransitionEvent =>
  isRecord(x) &&
  isString(x.run_id) &&
  (x.stage === null || STAGES.some((s) => s === x.stage)) &&
  NODE_STATUSES.some((s) => s === x.status) &&
  isString(x.at) &&
  isOptional(isString)(x.skill_id) &&
  isOptional(isString)(x.detail);

const isMcpTool = (x: unknown): x is McpTool =>
  isRecord(x) && isString(x.name) && isString(x.description) && (x.schema === null || isRecord(x.schema));

export const isMcpStatus: Guard<McpServerStatusEvent> = (x): x is McpServerStatusEvent =>
  isRecord(x) &&
  isString(x.server) &&
  isBoolean(x.connected) &&
  (x.latency_ms === null || isNumber(x.latency_ms)) &&
  arrayOf(isMcpTool)(x.tools);

export const isSystemStats: Guard<SystemStatsEvent> = (x): x is SystemStatsEvent =>
  isRecord(x) && isNumber(x.cpu_pct) && isNumber(x.mem_pct) && isNumber(x.mem_used_gb) && isNumber(x.net_mbps);

export const isRunSummary: Guard<RunSummary> = (x): x is RunSummary =>
  isRecord(x) &&
  isString(x.id) &&
  isString(x.skill_id) &&
  isString(x.status) &&
  isStringOrNull(x.error_type) &&
  isRecord(x.input) &&
  isString(x.created_at) &&
  isStringOrNull(x.started_at) &&
  isStringOrNull(x.finished_at);

export const isPendingApproval: Guard<PendingApproval> = (x): x is PendingApproval =>
  isRecord(x) &&
  isString(x.id) &&
  isString(x.tool) &&
  arrayOf(isString)(x.hidden_fields) &&
  isString(x.expires_at);

export const isHealthEvent: Guard<{ state: string }> = (x): x is { state: string } =>
  isRecord(x) && isString(x.state);

export const isApprovalsState: Guard<{ reason: string | null }> = (x): x is { reason: string | null } =>
  isRecord(x) && isStringOrNull(x.reason);

const WORKER_STATES: readonly string[] = ["running", "absent", "unknown"];

export const isWorkerState: Guard<WorkerStateEvent> = (x): x is WorkerStateEvent =>
  isRecord(x) && isString(x.state) && WORKER_STATES.includes(x.state) && isStringOrNull(x.reason);

export const isRunListState: Guard<RunListStateEvent> = (x): x is RunListStateEvent =>
  isRecord(x) && isStringOrNull(x.reason);

export const isEnvStatus: Guard<EnvStatus> = (x): x is EnvStatus =>
  isRecord(x) && isBoolean(x.found) && isBoolean(x.has_token) && isStringOrNull(x.path) &&
  isStringOrNull(x.api_base) && isString(x.api_source);

export const isAgentHandle: Guard<AgentHandle> = (x): x is AgentHandle =>
  isRecord(x) && isString(x.run_id) && isString(x.status);

export const isRunReport: Guard<RunReport> = (x): x is RunReport =>
  isRecord(x) && isStringOrNull(x.text) && isBoolean(x.truncated);

export const isContextManifest: Guard<ContextManifest> = (x): x is ContextManifest =>
  isRecord(x) &&
  isString(x.root) &&
  isOptional(isString)(x.origin) &&
  arrayOf(
    (f): f is ContextManifest["files"][number] =>
      isRecord(f) && isString(f.name) && isBoolean(f.present) && isNumber(f.size_bytes) && isNumber(f.est_tokens),
  )(x.files);

// ---- Integrations ----------------------------------------------------------------------------

const STATUSES = [
  "connected", "reconnect_required", "consent_required", "rate_limited", "unavailable", "disconnected",
] as const;
const PROVIDERS = ["outlook", "google", "icloud", "demo"] as const;
const KINDS = ["work", "school", "personal", "unknown"] as const;
const MONTH_STATES = ["fetched", "cached", "pending", "needs_sign_in", "failed"] as const;
const isNumberOrNull = (x: unknown): x is number | null => x === null || isNumber(x);

const isFetchSummary = (x: unknown): x is FetchSummary =>
  isRecord(x) && isString(x.month) && isString(x.outcome) && isString(x.finished_at) &&
  isNumberOrNull(x.retry_after_seconds);

const isCalendarAccount = (x: unknown): x is CalendarAccount =>
  isRecord(x) &&
  isString(x.id) &&
  PROVIDERS.some((p) => p === x.provider) &&
  isString(x.label) &&
  KINDS.some((k) => k === x.kind) &&
  isStringOrNull(x.email) &&
  STATUSES.some((s) => s === x.status) &&
  isBoolean(x.needs_sign_in) &&
  isBoolean(x.demo) &&
  (x.last_fetch === null || isFetchSummary(x.last_fetch)) &&
  (x.last_ok_fetch === null || isFetchSummary(x.last_ok_fetch));

export const isCalendarAccounts: Guard<CalendarAccounts> = (x): x is CalendarAccounts =>
  isRecord(x) && arrayOf(isCalendarAccount)(x.connections);

const isCalendarInfo = (x: unknown): x is CalendarInfo =>
  isRecord(x) && isString(x.id) && isString(x.name) && isBoolean(x.is_default) && isBoolean(x.enabled);

export const isCalendarList: Guard<CalendarList> = (x): x is CalendarList =>
  isRecord(x) && isBoolean(x.loaded) && arrayOf(isCalendarInfo)(x.calendars);

const RUNTIMES = ["ollama", "lmstudio", "llamacpp", "jan"];
const isLocalModel: Guard<LocalModel> = (x): x is LocalModel =>
  isRecord(x) && isString(x.runtime) && RUNTIMES.includes(x.runtime) && isString(x.model);

export const isLocalModels: Guard<LocalModels> = (x): x is LocalModels =>
  isRecord(x) &&
  arrayOf(isLocalModel)(x.detected) &&
  (x.selected === null || isLocalModel(x.selected)) &&
  isBoolean(x.pinned) &&
  (x.stages === undefined ||
    (isRecord(x.stages) && Object.values(x.stages).every((m) => m === null || isLocalModel(m))));

export const isStageEvent: Guard<StageEvent> = (x): x is StageEvent =>
  isRecord(x) &&
  isString(x.run_id) &&
  (STAGES as readonly unknown[]).includes(x.stage) &&
  (x.state === "running" || x.state === "completed" || x.state === "failed" || x.state === "not_run") &&
  isStringOrNull(x.model);

const isMonthEvent: Guard<MonthEvent> = (x): x is MonthEvent =>
  isRecord(x) &&
  isString(x.connection_id) &&
  isString(x.calendar_id) &&
  isString(x.provider_event_id) &&
  isString(x.title) &&
  isStringOrNull(x.location) &&
  isBoolean(x.all_day) &&
  isStringOrNull(x.starts_at) &&
  isStringOrNull(x.ends_at) &&
  isStringOrNull(x.start_date) &&
  isStringOrNull(x.end_date);

export const isCalendarMonth: Guard<CalendarMonth> = (x): x is CalendarMonth =>
  isRecord(x) &&
  isString(x.month) &&
  isBoolean(x.truncated) &&
  arrayOf(isMonthEvent)(x.events) &&
  arrayOf((c): c is CalendarMonth["connections"][number] =>
    isRecord(c) && isString(c.connection_id) && isString(c.state) && isStringOrNull(c.outcome))(x.connections);

export const isCalendarEnabled: Guard<CalendarEnabled> = (x): x is CalendarEnabled =>
  isRecord(x) && isString(x.id) && isBoolean(x.enabled);

export const isMonthRefresh: Guard<MonthRefresh> = (x): x is MonthRefresh =>
  isRecord(x) &&
  isString(x.month) &&
  arrayOf(
    (c): c is MonthRefresh["connections"][number] =>
      isRecord(c) && isString(c.connection_id) && MONTH_STATES.some((s) => s === c.state) &&
      isStringOrNull(c.outcome) && isNumberOrNull(c.retry_after_seconds) && isStringOrNull(c.loaded_at),
  )(x.connections);

const isProviderInfo = (x: unknown): x is ProviderInfo =>
  isRecord(x) && isBoolean(x.configured) && isBoolean(x.sign_in_available) && isString(x.listener) &&
  (x.tokens === null || x.tokens === "encrypted" || x.tokens === "encryption_unavailable" || x.tokens === "memory_only") &&
  arrayOf(isString)(x.steps);

export const isCalendarProviders: Guard<CalendarProviders> = (x): x is CalendarProviders =>
  isRecord(x) &&
  isProviderInfo(x.outlook) &&
  isProviderInfo(x.google) &&
  isBoolean(x.icloud_configured) &&
  isBoolean(x.demo_enabled) &&
  arrayOf(
    (a): a is CalendarProviders["attempts"][number] =>
      isRecord(a) && isString(a.attempt_id) && isString(a.provider) && isString(a.label) && isString(a.status) &&
      isStringOrNull(a.connection_id) && isString(a.started_at),
  )(x.attempts);

export const isStringArray: Guard<string[]> = arrayOf(isString);

/** Resolve with `value` if it passes `guard`, else reject with the reason code the UI already handles. */
export function verified<T>(guard: Guard<T>, value: unknown): T {
  if (!guard(value)) throw "bad_response"; // a reason code, like every other IPC error
  return value;
}

const isWorkOrderStatus = (x: unknown): x is WorkOrderStatus =>
  isString(x) && (WORK_ORDER_STATUSES as readonly string[]).includes(x);

export const isWorkOrderSummary: Guard<WorkOrderSummary> = (x): x is WorkOrderSummary =>
  isRecord(x) &&
  isString(x.id) &&
  isStringOrNull(x.type) &&
  isWorkOrderStatus(x.status) &&
  isStringOrNull(x.reason) &&
  isStringOrNull(x.title) &&
  isStringOrNull(x.approval_request_id) &&
  isString(x.created_at) &&
  isString(x.updated_at);

const isWorkOrderEvent: Guard<WorkOrderEventView> = (x): x is WorkOrderEventView =>
  isRecord(x) &&
  isNumber(x.seq) &&
  isString(x.kind) &&
  (x.from_status === null || isWorkOrderStatus(x.from_status)) &&
  (x.to_status === null || isWorkOrderStatus(x.to_status)) &&
  isStringOrNull(x.reason) &&
  isString(x.at);

export const isWorkOrderList: Guard<WorkOrderSummary[]> = arrayOf(isWorkOrderSummary);

export const isWorkOrderDetail: Guard<WorkOrderDetail> = (x): x is WorkOrderDetail =>
  isWorkOrderSummary(x) &&
  isRecord(x) &&
  (x.approval === null ||
    (isRecord(x.approval) && isString(x.approval.request_id) && isString(x.approval.status) && isString(x.approval.expires_at))) &&
  arrayOf((s): s is { seq: number; tool: string; verifier: string } =>
    isRecord(s) && isNumber(s.seq) && isString(s.tool) && isString(s.verifier))(x.steps) &&
  arrayOf(isWorkOrderEvent)(x.history) &&
  (x.receipt === null ||
    (isRecord(x.receipt) && isString(x.receipt.id) && isString(x.receipt.tool) && isString(x.receipt.source) &&
      isString(x.receipt.adapter) && isString(x.receipt.recorded_at))) &&
  (x.verification === null ||
    (isRecord(x.verification) && isString(x.verification.verifier) && isString(x.verification.status) &&
      isString(x.verification.reason) && isString(x.verification.checked_at)));
