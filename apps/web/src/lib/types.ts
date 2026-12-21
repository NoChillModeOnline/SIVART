// Mirrors the Pydantic models in packages/runs and apps/api/runs.py. Keep in sync by hand for now.

export type RunStatus =
  | "queued"
  | "running"
  | "awaiting_approval"
  | "succeeded"
  | "failed"
  | "cancelling"
  | "cancelled";

export const TERMINAL: readonly RunStatus[] = ["succeeded", "failed", "cancelled"];
export const ACTIVE: readonly RunStatus[] = ["queued", "running", "cancelling"];

export interface Usage {
  measured: boolean;
  note?: string;
  input_tokens?: number | null;
  output_tokens?: number | null;
  billed_usd?: number | null;
}

export interface Run {
  id: string;
  skill_id: string;
  skill_version: string;
  manifest_hash: string;
  input: Record<string, unknown>;
  requested_by: string;
  status: RunStatus;
  provider: string | null;
  model: string | null;
  routing_reason: string | null;
  usage: Usage | null;
  error_type: string | null;
  cancel_requested: boolean;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface Artifact {
  id: string;
  run_id: string;
  relpath: string;
  sha256: string;
  media_type: string;
  size_bytes: number;
  created_at: string;
}

export interface RunDetail {
  run: Run;
  artifacts: Artifact[];
}

export interface Skill {
  id: string;
  version: string;
  description: string;
  risk_tier: string;
  approval_required: boolean;
  timeout_seconds: number;
  schedulable: boolean;
  manifest_hash: string;
  input_schema: {
    properties?: Record<string, { type?: string; title?: string; description?: string }>;
    required?: string[];
  };
}

export interface ProviderStatus {
  provider: string;
  is_model: boolean;
  reason: string;
  /** Whether a worker is running. Only a worker moves a run out of `queued`; `unknown` = the API could not tell. */
  worker: "running" | "absent" | "unknown";
}

export type EventKind = "status" | "commentary" | "artifact" | "error";

export interface RunEventView {
  seq: number;
  kind: EventKind;
  source: "system" | "model";
  payload: Record<string, unknown>;
  at: string;
}

/** Mirrors packages/policy/approvals.py. The API never returns sealed arguments. */
export type ApprovalStatus = "pending" | "approved" | "denied" | "expired" | "consumed" | "failed";

export interface ApprovalRequest {
  id: string;
  tool: string;
  fingerprint: string;
  idempotency_key: string;
  arguments_redacted: Record<string, unknown>;
  requested_by: string;
  status: ApprovalStatus;
  created_at: string;
  expires_at: string;
  decided_at: string | null;
  decided_by: string | null;
  hidden_fields: string[];
}

export interface Health {
  status: string;
  checks: Record<string, string>;
}

/** Mirrors apps/api/workorders.py and packages/orchestrator/models.py. */
export type WorkOrderStatus =
  | "captured"
  | "planned"
  | "awaiting_approval"
  | "ready"
  | "running"
  | "verifying"
  | "completed"
  | "blocked"
  | "denied"
  | "cancelled"
  | "failed"
  | "needs_reconciliation";

export interface WorkOrderSummary {
  id: string;
  type: "create_task" | "create_note" | null;
  status: WorkOrderStatus;
  reason: string | null;
  title: string | null;
  approval_request_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface WorkOrderEventView {
  seq: number;
  kind: "status" | "action_completed" | "verification";
  from_status: WorkOrderStatus | null;
  to_status: WorkOrderStatus | null;
  reason: string | null;
  detail: Record<string, string | number | boolean | null>;
  at: string;
}

export interface WorkOrderDetail extends WorkOrderSummary {
  approval: { request_id: string; status: ApprovalStatus; expires_at: string } | null;
  steps: { seq: number; tool: string; verifier: string }[];
  history: WorkOrderEventView[];
  receipt: {
    id: string;
    tool: string;
    source: "executor" | "reconciled";
    adapter: string;
    recorded_at: string;
  } | null;
  verification: {
    verifier: string;
    status: "passed" | "failed" | "inconclusive";
    reason: string;
    checked_at: string;
    evidence: Record<string, string | number | boolean | null>;
  } | null;
}

// ---- Integrations (calendar accounts). Mirrors apps/api/integrations.py and calendar_routes.py.
// Calendar (ADR 0007). Labels, titles and calendar names come from outside: render them as text
// only, never as markup. Mirrors apps/api/calendar_routes.py by hand.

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

export interface CalendarConnection {
  id: string;
  provider: CalendarProvider;
  label: string;
  kind: "work" | "school" | "personal" | "unknown";
  email: string | null;
  status: ConnectionStatus;
  needs_sign_in: boolean;
  demo: boolean;
  last_fetch: FetchSummary | null;
  last_ok_fetch: FetchSummary | null;
}

export interface CalendarConnections {
  connections: CalendarConnection[];
}

export interface ProviderInfo {
  configured: boolean;
  sign_in_available: boolean;
  listener: string;
  tokens: "encrypted" | "encryption_unavailable" | "memory_only" | null;
  steps: string[];
  /** Where the sign-in app's id comes from; the id itself is never sent. */
  source: "env" | "saved" | null;
  /** How ids saved from the page are kept (only when `source` is "saved"). */
  credentials: "encrypted" | "encryption_unavailable" | "memory_only" | null;
  /** The return address to register with the provider (Outlook only needs this). */
  redirect_uri: string | null;
}

export interface SignInAttempt {
  attempt_id: string;
  provider: CalendarProvider;
  label: string;
  status: "pending" | "connected" | "consent_required" | "abandoned" | "failed";
  connection_id: string | null;
  started_at: string;
}

export interface CalendarProviders {
  outlook: ProviderInfo;
  google: ProviderInfo;
  icloud_configured: boolean;
  demo_enabled: boolean;
  attempts: SignInAttempt[];
}

export interface SignInStart {
  authorization_url: string;
  attempt_id: string;
  expires_in_seconds: number;
}

export type SignInKind = "work" | "school";

export interface CalendarSourceInfo {
  id: string;
  name: string;
  is_default: boolean;
  enabled: boolean;
}

export interface CalendarSources {
  loaded: boolean;
  calendars: CalendarSourceInfo[];
}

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
  web_link: string | null;
  meeting_link: string | null;
}

export interface ConnectionMonth {
  connection_id: string;
  /** "pending": the fetch is still running on the server; the stored month is shown meanwhile. */
  state: "fetched" | "cached" | "pending" | "needs_sign_in" | "failed";
  outcome: string | null;
  retry_after_seconds: number | null;
  loaded_at: string | null;
  truncated: boolean;
}

/** What a Refresh press answers: outcome codes, never event text. */
export interface MonthRefresh {
  month: string;
  connections: ConnectionMonth[];
}

export interface CalendarMonth extends MonthRefresh {
  events: MonthEvent[];
  truncated: boolean;
}
