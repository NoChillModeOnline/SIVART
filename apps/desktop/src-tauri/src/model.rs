//! Wire types shared with the frontend. Mirrored by hand in `src/lib/types.ts`.

use serde::{Deserialize, Serialize};
use serde_json::Value;

/// A request to start a registered skill. Never a shell command: the API validates `skill_id`
/// against its registry and `input` against the skill's manifest.
#[derive(Debug, Deserialize)]
pub struct AgentTask {
    pub skill_id: String,
    pub input: Value,
}

#[derive(Debug, Serialize)]
pub struct AgentHandle {
    pub run_id: String,
    pub status: String,
}

#[derive(Debug, Serialize, PartialEq)]
pub struct ContextFile {
    pub name: String,
    pub present: bool,
    pub size_bytes: u64,
    pub est_tokens: u64,
}

#[derive(Debug, Serialize, PartialEq)]
pub struct ContextManifest {
    pub root: String,
    /// Display-only web URL of the `origin` remote, credentials stripped. Never fetched or opened.
    pub origin: Option<String>,
    pub files: Vec<ContextFile>,
}

#[derive(Clone, Debug, Serialize)]
pub struct StdoutEvent {
    pub run_id: String,
    pub stream: &'static str,
    pub text: String,
}

/// A run reporting progress through one DAG stage, and the model doing it.
#[derive(Clone, Debug, Serialize)]
pub struct StageEvent {
    pub run_id: String,
    pub stage: String,
    pub state: String,
    pub model: Option<String>,
}

/// One run as the Runs list shows it. `input` is echoed so a failed run can be retried.
#[derive(Clone, Debug, Serialize, PartialEq)]
pub struct RunSummary {
    pub id: String,
    pub skill_id: String,
    pub status: String,
    /// Reason code or exception type; never a message.
    pub error_type: Option<String>,
    pub input: Value,
    pub created_at: String,
    pub started_at: Option<String>,
    pub finished_at: Option<String>,
}

/// A finished run's report: the first text artifact, shown as plain text and size-capped.
#[derive(Debug, Serialize)]
pub struct RunReport {
    pub text: Option<String>,
    pub truncated: bool,
}

/// A pending approval as the owner may see it: the API's redacted arguments, never raw values.
#[derive(Clone, Debug, Serialize, PartialEq)]
pub struct PendingApproval {
    pub id: String,
    pub tool: String,
    pub arguments: Value,
    pub hidden_fields: Vec<String>,
    pub expires_at: String,
}

#[derive(Clone, Debug, Serialize)]
pub struct StateTransitionEvent {
    pub run_id: String,
    pub skill_id: Option<String>,
    /// Exception type or reason code from the run (`error_type`); never a message.
    pub detail: Option<String>,
    pub stage: Option<&'static str>,
    pub status: &'static str,
    pub at: String,
}

/// Whether the pending-approvals poll works. `reason` is a reason code only (never a body); null = fine.
#[derive(Clone, Debug, Serialize, PartialEq)]
pub struct ApprovalsStateEvent {
    pub reason: Option<String>,
}

/// Whether a worker is running (only a worker moves a run out of `queued`). `state` is `running`,
/// `absent` or `unknown`; `reason` is a reason code (never a body) and is set only for `unknown`.
#[derive(Clone, Debug, Serialize, PartialEq)]
pub struct WorkerStateEvent {
    pub state: &'static str,
    pub reason: Option<String>,
}

/// Whether the run-list poll works. `reason` is a reason code only; null = fine. The last good list
/// is kept, so a failure shows as "not refreshed", never as "no runs".
#[derive(Clone, Debug, Serialize, PartialEq)]
pub struct RunListStateEvent {
    pub reason: Option<String>,
}

#[derive(Clone, Debug, Serialize)]
pub struct HealthEvent {
    pub state: &'static str,
}

#[derive(Clone, Debug, Serialize)]
pub struct McpTool {
    pub name: String,
    pub description: String,
    pub schema: Value,
}

#[derive(Clone, Debug, Serialize)]
pub struct McpServerStatusEvent {
    pub server: String,
    pub connected: bool,
    pub latency_ms: Option<u64>,
    pub tools: Vec<McpTool>,
}
