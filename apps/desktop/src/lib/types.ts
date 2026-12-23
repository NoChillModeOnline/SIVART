// Mirrors the Rust types in src-tauri/src/model.rs. Keep in sync by hand.

export type Autonomy = "manual" | "semi-autonomous" | "full";
export const AUTONOMY_LEVELS: readonly Autonomy[] = ["manual", "semi-autonomous", "full"];
export const AUTONOMY_LABEL: Record<Autonomy, string> = {
  manual: "Manual",
  "semi-autonomous": "Semi-Auto",
  full: "Full",
};

export type Stage = "SCANNER" | "PLANNER" | "WORKER" | "AUDITOR";
export const STAGES: readonly Stage[] = ["SCANNER", "PLANNER", "WORKER", "AUDITOR"];

/**
 * `queued` is a run waiting for a worker (nothing is running yet). `not_reported` is a stage the run
 * status cannot tell us about (skills do not report planning), shown honestly instead of invented.
 */
export type NodeStatus =
  | "idle"
  | "queued"
  | "running"
  | "blocked_for_approval"
  | "completed"
  | "failed"
  | "not_reported"
  | "not_run";

/** Whether a worker process is running. `unknown` means the API could not say, never "absent". */
export type WorkerState = "running" | "absent" | "unknown";

/** `GET /status` as the desktop reads it through Rust: the worker check and why it may be unknown. */
export interface WorkerStateEvent {
  state: WorkerState;
  /** Reason code when `unknown`; never a body. */
  reason: string | null;
}

/** Whether the run-list poll is working. `reason` null = fine; the last good list stays on screen. */
export interface RunListStateEvent {
  reason: string | null;
}

export type RiskGrade = "low" | "medium" | "critical";

/** What the UI asks the backend to start. The backend maps it to a registered skill; never a shell. */
export interface AgentTask {
  skill_id: string;
  input: Record<string, unknown>;
}

export interface AgentHandle {
  run_id: string;
  status: string;
}

export interface ContextFile {
  name: string;
  present: boolean;
  size_bytes: number;
  /** Rough estimate: bytes / 4. */
  est_tokens: number;
}

export interface ContextManifest {
  root: string;
  /** Web URL of the origin remote, shown as text only. Null when there is none we can show. */
  origin?: string | null;
  files: ContextFile[];
}

// ---- IPC event payloads -------------------------------------------------------------------

export interface StdoutEvent {
  run_id: string;
  stream: "stdout" | "stderr";
  text: string;
}

/** What the desktop may know about the repo's .env. The token itself never leaves the Rust side. */
export interface EnvStatus {
  found: boolean;
  has_token: boolean;
  path: string | null;
  /** The API address the app will use, or null if it refused the configured one. Not a secret. */
  api_base: string | null;
  /** Where that address came from: "environment", ".env" or "default". */
  api_source: string;
}

export interface RunSummary {
  id: string;
  skill_id: string;
  status: string;
  /** Reason code or exception type of a failed run; never a message. */
  error_type: string | null;
  input: Record<string, unknown>;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface RunReport {
  /** Plain text. Render it as text, never as HTML. */
  text: string | null;
  truncated: boolean;
}

export interface PendingApproval {
  id: string;
  tool: string;
  arguments: unknown;
  hidden_fields: string[];
  expires_at: string;
}

export interface StateTransitionEvent {
  run_id: string;
  skill_id?: string | null;
  /** Reason code or exception type of a failed run; never a message. */
  detail?: string | null;
  stage: Stage | null;
  status: NodeStatus;
  at: string;
}

export interface McpTool {
  name: string;
  description: string;
  /** The tool's JSON schema; null when the API gave none. */
  schema: Record<string, unknown> | null;
}

export interface McpServerStatusEvent {
  server: string;
  connected: boolean;
  latency_ms: number | null;
  tools: McpTool[];
}

export interface SystemStatsEvent {
  cpu_pct: number;
  mem_pct: number;
  mem_used_gb: number;
  net_mbps: number;
}

// ---- Approvals ----------------------------------------------------------------------------

export type ApprovalKind = "shell" | "delete" | "network" | "patch" | "tool";

export interface ApprovalRequest {
  id: string;
  kind: ApprovalKind;
  /** Top-level argument names the API could not show in full. */
  hidden?: string[];
  /** ISO time after which the API will refuse a decision. */
  expiresAt?: string;
  risk: RiskGrade;
  title: string;
  /** Exact command or unified patch, shown verbatim as text (never rendered as HTML). */
  body: string;
}

// ---- Generative UI ------------------------------------------------------------------------

export interface ChartSeries {
  label: string;
  points: number[];
}

export type Widget =
  | { type: "chart"; title: string; variant: "line" | "bar"; labels: string[]; series: ChartSeries[] }
  | { type: "form"; title: string; fields: FormField[] }
  | { type: "table"; title: string; columns: string[]; rows: string[][] }
  | { type: "config"; title: string; options: ConfigOption[] };

export interface FormField {
  name: string;
  label: string;
  kind: "text" | "number" | "select";
  options?: string[];
}

export interface ConfigOption {
  key: string;
  label: string;
  value: boolean;
}

// ---- Integrations (calendar accounts) -----------------------------------------------------
// Mirrors the owner API's /calendar answers (apps/api/calendar_routes.py). Text here
// (labels, calendar names) can come from outside: show it as text only, never as markup.

export type CalendarProvider = "outlook" | "google" | "icloud" | "demo";

export type ConnectionStatus =
  | "connected"
  | "reconnect_required"
  | "consent_required"
  | "rate_limited"
  | "unavailable"
  | "disconnected";

export interface FetchSummary {
  month: string;
  outcome: string;
  finished_at: string;
  retry_after_seconds: number | null;
}

/** One connected calendar account (`GET /calendar/connections`). Label and email are text only. */
export interface CalendarAccount {
  id: string;
  provider: CalendarProvider;
  label: string;
  kind: "work" | "school" | "personal" | "unknown";
  email: string | null;
  status: ConnectionStatus;
  needs_sign_in: boolean;
  /** True for sample-data accounts (decided by the API from the provider, never the label). */
  demo: boolean;
  last_fetch: FetchSummary | null;
  last_ok_fetch: FetchSummary | null;
}

export interface CalendarAccounts {
  connections: CalendarAccount[];
}

export interface CalendarInfo {
  id: string;
  name: string;
  is_default: boolean;
  enabled: boolean;
}

export interface CalendarList {
  /** False until a month was first loaded: calendars are listed by a fetch. */
  loaded: boolean;
  calendars: CalendarInfo[];
}

/** A model on this computer, and which local server has it. */
export interface LocalModel {
  runtime: "ollama" | "lmstudio" | "llamacpp" | "jan";
  model: string;
}

/** Models the API found, the owner's pick (null = automatic) and whether OLLAMA_MODEL overrides it. */
/** A run reporting progress through one stage, and the model doing it. */
export interface StageEvent {
  run_id: string;
  stage: Stage;
  state: "running" | "completed" | "failed" | "not_run";
  model: string | null;
}
export interface LocalModels {
  detected: LocalModel[];
  selected: LocalModel | null;
  /** Each stage's own pick; null follows the app-wide choice. Absent from an older API. */
  stages?: Partial<Record<Stage, LocalModel | null>>;
  pinned: boolean;
}

export interface CalendarEnabled {
  id: string;
  enabled: boolean;
}

/** One calendar event as the API returns it. The text is from outside: show it as text only. */
export interface MonthEvent {
  connection_id: string;
  calendar_id: string;
  provider_event_id: string;
  series_id: string | null;
  title: string;
  location: string | null;
  all_day: boolean;
  starts_at: string | null;
  ends_at: string | null;
  start_date: string | null;
  end_date: string | null; // exclusive
  time_zone: string | null;
}

/** One account's stored month, with how its fetch went. */
export interface CalendarMonth {
  month: string;
  connections: { connection_id: string; state: string; outcome: string | null }[];
  events: MonthEvent[];
  truncated: boolean;
}

/** What a month refresh says per account (events are not used here). */
export interface MonthRefresh {
  month: string;
  connections: {
    connection_id: string;
    state: "fetched" | "cached" | "pending" | "needs_sign_in" | "failed";
    outcome: string | null;
    retry_after_seconds: number | null;
    loaded_at: string | null;
  }[];
}

export interface ProviderInfo {
  configured: boolean;
  sign_in_available: boolean;
  listener: string;
  tokens: "encrypted" | "encryption_unavailable" | "memory_only" | null;
  steps: string[];
}

/** `GET /calendar/providers`: what is set up, and recent sign-ins. */
export interface CalendarProviders {
  outlook: ProviderInfo;
  google: ProviderInfo;
  icloud_configured: boolean;
  demo_enabled: boolean;
  attempts: { attempt_id: string; provider: string; label: string; status: string; connection_id: string | null; started_at: string }[];
}

/** Work orders (ADR 0005). Mirrors apps/api/workorders.py by hand. Titles and reasons are text only. */
export const WORK_ORDER_STATUSES = [
  "captured",
  "planned",
  "awaiting_approval",
  "ready",
  "running",
  "verifying",
  "completed",
  "blocked",
  "denied",
  "cancelled",
  "failed",
  "needs_reconciliation",
] as const;
export type WorkOrderStatus = (typeof WORK_ORDER_STATUSES)[number];

export type WorkOrderAction = "execute" | "cancel" | "reconcile";

export interface WorkOrderSummary {
  id: string;
  type: string | null;
  status: WorkOrderStatus;
  reason: string | null;
  title: string | null;
  approval_request_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface WorkOrderEventView {
  seq: number;
  kind: string;
  from_status: WorkOrderStatus | null;
  to_status: WorkOrderStatus | null;
  reason: string | null;
  at: string;
}

export interface WorkOrderDetail extends WorkOrderSummary {
  approval: { request_id: string; status: string; expires_at: string } | null;
  steps: { seq: number; tool: string; verifier: string }[];
  history: WorkOrderEventView[];
  receipt: { id: string; tool: string; source: string; adapter: string; recorded_at: string } | null;
  verification: { verifier: string; status: string; reason: string; checked_at: string } | null;
}
