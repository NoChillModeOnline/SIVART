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
  | "not_reported";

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
// Mirrors the owner API's /integrations/outlook and /integrations/calendar answers. Text here
// (labels, calendar names) can come from outside: show it as text only, never as markup.

export type AccountStatus =
  | "disconnected"
  | "connected"
  | "syncing"
  | "stale"
  | "rate_limited"
  | "expired"
  | "consent_required"
  | "error";

export interface SyncSummary {
  outcome: string;
  fetched: number;
  started_at: string;
  finished_at: string;
  retry_after_seconds: number | null;
}

export interface CalendarAccount {
  id: string;
  provider: "outlook" | "fake" | "icloud" | "google";
  label: string;
  tenant_kind: string;
  status: AccountStatus;
  /** True for sample-data accounts (decided by the API from the provider, never the label). */
  demo: boolean;
  last_sync: SyncSummary | null;
  last_ok_sync: SyncSummary | null;
}

export interface CalendarAccounts {
  accounts: CalendarAccount[];
  /** Whether the API lets this app add demo accounts. */
  demo_accounts_enabled: boolean;
}

export interface CalendarInfo {
  id: string;
  name: string;
  enabled: boolean;
  demo: boolean;
}

export interface CalendarList {
  /** False until the account's first sync: calendars appear only after one. */
  synced: boolean;
  calendars: CalendarInfo[];
}

export interface CalendarEnabled {
  id: string;
  enabled: boolean;
}

export type SyncOutcome = "ok" | "rate_limited" | "expired" | "consent_required" | "error" | "inconclusive" | "refused";

export interface SyncReport {
  outcome: SyncOutcome;
  reason: string | null;
  fetched: number;
  calendars: number | null;
  retry_after_seconds: number | null;
  replayed: boolean;
}

export interface OutlookStatus {
  state: "disconnected" | "configured";
  configured: boolean;
  /** Plain setup steps the API writes; shown while sign-in is not set up. */
  steps: string[];
  listener: { running: boolean; reason: string };
  /** True when the token cache is encrypted on disk, false when memory-only, null when unknown. */
  cache_persisted: boolean | null;
  attempts: { attempt_id: string; label: string; kind: string; status: string; account_id: string | null; started_at: string }[];
}
