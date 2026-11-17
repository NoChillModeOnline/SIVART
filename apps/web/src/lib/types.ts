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
  type: "create_task" | null;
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
