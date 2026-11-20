import { STAGES } from "./types";
import type {
  AgentHandle,
  CalendarAccount,
  CalendarAccounts,
  CalendarEnabled,
  CalendarInfo,
  CalendarList,
  ContextManifest,
  EnvStatus,
  McpServerStatusEvent,
  McpTool,
  NodeStatus,
  OutlookStatus,
  PendingApproval,
  RunListStateEvent,
  RunReport,
  RunSummary,
  StateTransitionEvent,
  StdoutEvent,
  SyncReport,
  SyncSummary,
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

const ACCOUNT_STATUSES = [
  "disconnected", "connected", "syncing", "stale", "rate_limited", "expired", "consent_required", "error",
] as const;
const SYNC_OUTCOMES = ["ok", "rate_limited", "expired", "consent_required", "error", "inconclusive", "refused"] as const;
const isNumberOrNull = (x: unknown): x is number | null => x === null || isNumber(x);

const isSyncSummary = (x: unknown): x is SyncSummary =>
  isRecord(x) && isString(x.outcome) && isNumber(x.fetched) && isString(x.started_at) &&
  isString(x.finished_at) && isNumberOrNull(x.retry_after_seconds);

const isCalendarAccount = (x: unknown): x is CalendarAccount =>
  isRecord(x) &&
  isString(x.id) &&
  (x.provider === "outlook" || x.provider === "fake" ||
    x.provider === "icloud" || x.provider === "google") &&
  isString(x.label) &&
  isString(x.tenant_kind) &&
  ACCOUNT_STATUSES.some((s) => s === x.status) &&
  isBoolean(x.demo) &&
  (x.last_sync === null || isSyncSummary(x.last_sync)) &&
  (x.last_ok_sync === null || isSyncSummary(x.last_ok_sync));

export const isCalendarAccounts: Guard<CalendarAccounts> = (x): x is CalendarAccounts =>
  isRecord(x) && arrayOf(isCalendarAccount)(x.accounts) && isBoolean(x.demo_accounts_enabled);

const isCalendarInfo = (x: unknown): x is CalendarInfo =>
  isRecord(x) && isString(x.id) && isString(x.name) && isBoolean(x.enabled) && isBoolean(x.demo);

export const isCalendarList: Guard<CalendarList> = (x): x is CalendarList =>
  isRecord(x) && isBoolean(x.synced) && arrayOf(isCalendarInfo)(x.calendars);

export const isCalendarEnabled: Guard<CalendarEnabled> = (x): x is CalendarEnabled =>
  isRecord(x) && isString(x.id) && isBoolean(x.enabled);

export const isSyncReport: Guard<SyncReport> = (x): x is SyncReport =>
  isRecord(x) &&
  SYNC_OUTCOMES.some((o) => o === x.outcome) &&
  isStringOrNull(x.reason ?? null) &&
  isNumber(x.fetched) &&
  isNumberOrNull(x.calendars ?? null) &&
  isNumberOrNull(x.retry_after_seconds ?? null) &&
  isBoolean(x.replayed);

export const isOutlookStatus: Guard<OutlookStatus> = (x): x is OutlookStatus =>
  isRecord(x) &&
  (x.state === "disconnected" || x.state === "configured") &&
  isBoolean(x.configured) &&
  arrayOf(isString)(x.steps) &&
  isRecord(x.listener) && isBoolean(x.listener.running) && isString(x.listener.reason) &&
  (x.cache_persisted === null || isBoolean(x.cache_persisted)) &&
  arrayOf(
    (a): a is OutlookStatus["attempts"][number] =>
      isRecord(a) && isString(a.attempt_id) && isString(a.label) && isString(a.kind) && isString(a.status) &&
      isStringOrNull(a.account_id) && isString(a.started_at),
  )(x.attempts);

export const isStringArray: Guard<string[]> = arrayOf(isString);

/** Resolve with `value` if it passes `guard`, else reject with the reason code the UI already handles. */
export function verified<T>(guard: Guard<T>, value: unknown): T {
  if (!guard(value)) throw "bad_response"; // a reason code, like every other IPC error
  return value;
}
