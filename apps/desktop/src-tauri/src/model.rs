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
    pub files: Vec<ContextFile>,
}

#[derive(Clone, Debug, Serialize)]
pub struct StdoutEvent {
    pub run_id: String,
    pub stream: &'static str,
    pub text: String,
}

#[derive(Clone, Debug, Serialize)]
pub struct StateTransitionEvent {
    pub run_id: String,
    pub stage: Option<&'static str>,
    pub status: &'static str,
    pub at: String,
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
