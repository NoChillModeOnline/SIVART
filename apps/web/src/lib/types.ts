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
}

export type EventKind = "status" | "commentary" | "artifact" | "usage" | "error";

export interface RunEventView {
  seq: number;
  kind: EventKind;
  source: "system" | "model";
  payload: Record<string, unknown>;
  at: string;
}

export interface Health {
  status: string;
  checks: Record<string, string>;
}
