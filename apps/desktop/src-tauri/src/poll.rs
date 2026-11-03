//! Background pollers that turn the SIVART API's state into the three IPC event channels.
//! Display only: nothing here can start, approve or change anything.

use crate::api::Api;
use crate::model::{
    HealthEvent, McpServerStatusEvent, McpTool, PendingApproval, RunSummary, StateTransitionEvent, StdoutEvent,
};
use serde_json::Value;
use std::collections::{HashMap, HashSet};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tauri::{AppHandle, Emitter};

const MAX_LINE: usize = 2_000;

/// Map an API run status onto a UI pipeline node. Skills do not report SPWA stages yet, so this is
/// an approximation: queued ~ SCANNER, running/awaiting ~ WORKER, succeeded ~ AUDITOR done.
pub fn map_status(status: &str) -> Option<(&'static str, &'static str)> {
    match status {
        "queued" => Some(("SCANNER", "running")),
        "running" | "cancelling" => Some(("WORKER", "running")),
        "awaiting_approval" => Some(("WORKER", "blocked_for_approval")),
        "succeeded" => Some(("AUDITOR", "completed")),
        "failed" | "cancelled" => Some(("WORKER", "failed")),
        _ => None,
    }
}

/// Pull `data:` payload out of one SSE frame, with its `event:` name.
pub fn parse_frame(frame: &str) -> Option<(String, Value)> {
    let mut event = String::from("message");
    let mut data = String::new();
    for line in frame.lines() {
        if let Some(v) = line.strip_prefix("event:") {
            event = v.trim().to_string();
        } else if let Some(v) = line.strip_prefix("data:") {
            data.push_str(v.trim_start());
        }
    }
    if data.is_empty() {
        return None;
    }
    Some((event, serde_json::from_str(&data).ok()?))
}

/// Make a run's error reason code readable in the terminal. Unknown codes pass through as-is.
pub fn describe_error(reason: &str) -> String {
    let hint = match reason {
        "path_denied" => " (the path is outside the API's REPO_ROOTS)",
        "invalid_input" => " (the skill rejected its input)",
        "timeout" => " (the run took too long)",
        _ => "",
    };
    format!("error: {reason}{hint}")
}

/// Text to show for an event: only an explicit string field, capped. Never the whole payload.
pub fn event_text(payload: &Value) -> Option<String> {
    let text = ["text", "message", "summary", "reason", "status"]
        .iter()
        .find_map(|k| payload.get(*k).and_then(Value::as_str))?;
    Some(text.chars().take(MAX_LINE).collect())
}

pub fn spawn_all(app: AppHandle, api: Arc<Api>) -> Vec<tauri::async_runtime::JoinHandle<()>> {
    vec![
        tauri::async_runtime::spawn(poll_runs(app.clone(), api.clone())),
        tauri::async_runtime::spawn(poll_approvals(app.clone(), api.clone())),
        tauri::async_runtime::spawn(poll_status(app, api)),
    ]
}

/// Read the fields an approver needs from one API approval. Anything malformed is skipped.
pub fn pending_from(v: &Value) -> Option<PendingApproval> {
    let text = |k: &str| v.get(k).and_then(Value::as_str).map(str::to_string);
    Some(PendingApproval {
        id: text("id")?,
        tool: text("tool")?,
        arguments: v.get("arguments_redacted").cloned().unwrap_or(Value::Null),
        hidden_fields: v
            .get("hidden_fields")
            .and_then(Value::as_array)
            .map(|a| a.iter().filter_map(|s| s.as_str().map(str::to_string)).collect())
            .unwrap_or_default(),
        expires_at: text("expires_at").unwrap_or_default(),
    })
}

/// Emits the full pending set whenever it changes, so approved or expired ones drop away.
async fn poll_approvals(app: AppHandle, api: Arc<Api>) {
    let mut last: Option<Vec<PendingApproval>> = None;
    loop {
        if let Ok(Value::Array(items)) = api.get_json("/approvals?status=pending").await {
            let pending: Vec<PendingApproval> = items.iter().filter_map(pending_from).collect();
            if last.as_ref() != Some(&pending) {
                let _ = app.emit("approval://pending", pending.clone());
                last = Some(pending);
            }
        }
        tokio::time::sleep(Duration::from_secs(2)).await;
    }
}

pub fn is_terminal(status: &str) -> bool {
    matches!(status, "succeeded" | "failed" | "cancelled")
}

/// History found on the first poll is not replayed (it would look like live activity), but every
/// run first seen afterwards is streamed from its first event, even one that is already finished:
/// that is what makes a sub-poll-interval run still show its output.
pub fn should_stream(first_poll: bool, status: &str, already: bool) -> bool {
    !already && !(first_poll && is_terminal(status))
}

/// Aborts every stream task when the poller is stopped (disconnect, emergency halt).
struct Streams(Vec<tauri::async_runtime::JoinHandle<()>>);
impl Drop for Streams {
    fn drop(&mut self) {
        self.0.iter().for_each(|h| h.abort());
    }
}

/// The id of the first text artifact in a run detail, if any.
pub fn first_text_artifact(detail: &Value) -> Option<String> {
    detail
        .get("artifacts")?
        .as_array()?
        .iter()
        .find(|a| {
            a.get("media_type")
                .and_then(Value::as_str)
                .is_some_and(|m| m.starts_with("text/"))
        })?
        .get("id")?
        .as_str()
        .map(str::to_string)
}

pub fn summary_from(run: &Value) -> Option<RunSummary> {
    let text = |k: &str| run.get(k).and_then(Value::as_str).map(str::to_string);
    Some(RunSummary {
        id: text("id")?,
        skill_id: text("skill_id")?,
        status: text("status")?,
        error_type: text("error_type"),
        input: run.get("input").cloned().unwrap_or(Value::Null),
        created_at: text("created_at").unwrap_or_default(),
        started_at: text("started_at"),
        finished_at: text("finished_at"),
    })
}

async fn poll_runs(app: AppHandle, api: Arc<Api>) {
    let mut seen: HashMap<String, String> = HashMap::new();
    let mut last_list: Vec<RunSummary> = Vec::new();
    let mut streamed: HashSet<String> = HashSet::new();
    let mut streams = Streams(Vec::new());
    let mut first_poll = true;
    loop {
        if let Ok(Value::Array(runs)) = api.get_json("/runs?limit=20").await {
            let list: Vec<RunSummary> = runs.iter().filter_map(summary_from).collect();
            if list != last_list {
                let _ = app.emit("run://list", list.clone());
                last_list = list;
            }
            for run in runs.iter().rev() {
                let (Some(id), Some(status)) = (
                    run.get("id").and_then(Value::as_str),
                    run.get("status").and_then(Value::as_str),
                ) else {
                    continue;
                };
                if seen.get(id).map(String::as_str) == Some(status) {
                    continue;
                }
                let historical = first_poll && is_terminal(status);
                seen.insert(id.to_string(), status.to_string());
                if !historical {
                    if let Some((stage, mapped)) = map_status(status) {
                        let _ = app.emit(
                            "agent://state-transition",
                            StateTransitionEvent {
                                run_id: id.to_string(),
                                skill_id: run.get("skill_id").and_then(Value::as_str).map(str::to_string),
                                detail: run.get("error_type").and_then(Value::as_str).map(str::to_string),
                                stage: Some(stage),
                                status: mapped,
                                at: run.get("created_at").and_then(Value::as_str).unwrap_or("").to_string(),
                            },
                        );
                    }
                }
                if should_stream(first_poll, status, streamed.contains(id)) {
                    streamed.insert(id.to_string());
                    streams.0.retain(|h| !h.inner().is_finished());
                    streams.0.push(tauri::async_runtime::spawn(stream_run(
                        app.clone(),
                        api.clone(),
                        id.to_string(),
                    )));
                }
            }
            first_poll = false;
        }
        tokio::time::sleep(Duration::from_secs(2)).await;
    }
}

/// Lay one run event out for the terminal. Model text arrives in small pieces, so commentary is joined
/// onto the current line instead of getting a line break per piece. Everything else (status, errors)
/// starts a fresh line and ends with one. Returns the text to show and whether a line is left open.
pub fn layout_line(kind: &str, text: &str, mid_line: bool) -> (String, bool) {
    if kind == "commentary" {
        return (text.to_string(), !text.ends_with('\n'));
    }
    let lead = if mid_line { "\n" } else { "" };
    (format!("{lead}{text}\n"), false)
}

async fn stream_run(app: AppHandle, api: Arc<Api>, run_id: String) {
    let Ok(mut resp) = api.open_events(&run_id, 0).await else { return };
    let emit = |stream: &'static str, text: String| {
        let _ = app.emit(
            "agent://stdout",
            StdoutEvent { run_id: run_id.clone(), stream, text },
        );
    };
    let mut buf = String::new();
    let mut mid_line = false;
    while let Ok(Some(chunk)) = resp.chunk().await {
        buf.push_str(&String::from_utf8_lossy(&chunk));
        while let Some(end) = buf.find("\n\n") {
            let frame: String = buf.drain(..end + 2).collect();
            let Some((name, payload)) = parse_frame(&frame) else { continue };
            if name == "end" {
                if mid_line {
                    emit("stdout", "\n".to_string()); // close the last line of model text
                }
                return;
            }
            let kind = payload.get("kind").and_then(Value::as_str).unwrap_or("");
            let stream = if kind == "error" { "stderr" } else { "stdout" };
            if let Some(text) = payload.get("payload").and_then(event_text) {
                let text = if stream == "stderr" { describe_error(&text) } else { text };
                let (shown, open) = layout_line(kind, &text, mid_line);
                mid_line = open;
                emit(stream, shown);
            }
        }
        if buf.len() > 1_000_000 {
            return; // a frame this large is not ours; give up rather than grow without bound
        }
    }
}

/// How the API answered: lets the UI tell a restart (unreachable) from an expired session.
pub fn health_state(result: &Result<Value, String>) -> &'static str {
    match result {
        Ok(Value::Array(_)) => "ok",
        Err(e) if e == "unauthorized" => "unauthorized",
        Err(e) if e == "unreachable" => "unreachable",
        _ => "error",
    }
}

async fn poll_status(app: AppHandle, api: Arc<Api>) {
    loop {
        let started = Instant::now();
        let skills = api.get_json("/skills").await;
        let latency = started.elapsed().as_millis() as u64;
        let _ = app.emit("api://health", HealthEvent { state: health_state(&skills) });
        let event = match skills {
            Ok(Value::Array(list)) => McpServerStatusEvent {
                server: "sivart-api".into(),
                connected: true,
                latency_ms: Some(latency),
                tools: list
                    .iter()
                    .filter_map(|s| {
                        Some(McpTool {
                            name: s.get("id")?.as_str()?.to_string(),
                            description: s.get("description")?.as_str()?.to_string(),
                            schema: s.get("input_schema").cloned().unwrap_or(Value::Null),
                        })
                    })
                    .collect(),
            },
            _ => McpServerStatusEvent {
                server: "sivart-api".into(),
                connected: false,
                latency_ms: None,
                tools: vec![],
            },
        };
        let _ = app.emit("mcp://server-status", event);
        tokio::time::sleep(Duration::from_secs(5)).await;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn streams_new_runs_even_when_already_finished_but_not_history() {
        assert!(should_stream(false, "succeeded", false)); // finished between polls
        assert!(should_stream(true, "running", false));
        assert!(!should_stream(true, "succeeded", false)); // history on connect
        assert!(!should_stream(false, "running", true)); // never twice
    }

    #[test]
    fn model_text_joins_one_line_and_other_events_break_it() {
        // pieces of one sentence stay on one line
        assert_eq!(layout_line("commentary", "The ", false), ("The ".into(), true));
        assert_eq!(layout_line("commentary", "repo", true), ("repo".into(), true));
        // a piece that ends a line closes it
        assert_eq!(layout_line("commentary", "done.\n", true), ("done.\n".into(), false));
        // a status after open model text starts on a fresh line; otherwise just ends with one
        assert_eq!(layout_line("status", "succeeded", true), ("\nsucceeded\n".into(), false));
        assert_eq!(layout_line("status", "queued", false), ("queued\n".into(), false));
        assert_eq!(layout_line("error", "error: x", false), ("error: x\n".into(), false));
    }

    #[test]
    fn health_tells_a_restart_from_an_expired_session() {
        assert_eq!(health_state(&Ok(json!([]))), "ok");
        assert_eq!(health_state(&Err("unauthorized".into())), "unauthorized");
        assert_eq!(health_state(&Err("unreachable".into())), "unreachable");
        assert_eq!(health_state(&Err("http_500".into())), "error");
        assert_eq!(health_state(&Ok(json!({}))), "error");
    }

    #[test]
    fn picks_the_first_text_artifact_only() {
        let detail = json!({"artifacts": [
            {"id": "a1", "media_type": "application/octet-stream"},
            {"id": "a2", "media_type": "text/markdown"},
            {"id": "a3", "media_type": "text/plain"}
        ]});
        assert_eq!(first_text_artifact(&detail).as_deref(), Some("a2"));
        assert_eq!(first_text_artifact(&json!({"artifacts": []})), None);
        assert_eq!(first_text_artifact(&json!({})), None);
    }

    #[test]
    fn run_summary_keeps_reason_codes_and_input_only() {
        let v = json!({
            "id": "r1", "skill_id": "project-status", "status": "failed", "error_type": "path_denied",
            "input": {"root": "F:/x"}, "created_at": "t0", "started_at": "t1", "finished_at": null,
            "requested_by": "owner", "manifest_hash": "h"
        });
        let s = summary_from(&v).unwrap();
        assert_eq!(s.error_type.as_deref(), Some("path_denied"));
        assert_eq!(s.input["root"], "F:/x");
        assert_eq!(s.finished_at, None);
        assert!(summary_from(&json!({"id": "r"})).is_none());
    }

    #[test]
    fn error_reasons_get_hints_and_unknown_ones_pass_through() {
        assert!(describe_error("path_denied").contains("REPO_ROOTS"));
        assert_eq!(describe_error("weird"), "error: weird");
    }

    #[test]
    fn statuses_map_and_unknown_is_ignored() {
        assert_eq!(map_status("awaiting_approval"), Some(("WORKER", "blocked_for_approval")));
        assert_eq!(map_status("cancelled"), Some(("WORKER", "failed")));
        assert_eq!(map_status("mystery"), None);
    }

    #[test]
    fn parses_frames_and_rejects_garbage() {
        let (name, v) = parse_frame("event: commentary\nid: 3\ndata: {\"kind\":\"status\"}\n\n").unwrap();
        assert_eq!(name, "commentary");
        assert_eq!(v["kind"], "status");
        assert!(parse_frame(": keepalive\n\n").is_none());
        assert!(parse_frame("data: not json\n\n").is_none());
    }

    #[test]
    fn pending_approval_carries_only_redacted_fields() {
        let v = json!({
            "id": "abc", "tool": "notes.append", "arguments_redacted": {"text": "[redacted]"},
            "hidden_fields": ["text"], "expires_at": "2026-01-01T00:00:00Z",
            "sealed_arguments": "ciphertext", "fingerprint": "f"
        });
        let p = pending_from(&v).unwrap();
        assert_eq!(p.tool, "notes.append");
        assert_eq!(p.hidden_fields, vec!["text"]);
        assert!(!format!("{p:?}").contains("ciphertext"));
        assert!(pending_from(&json!({"tool": "x"})).is_none());
    }

    #[test]
    fn event_text_takes_only_string_fields_and_caps_length() {
        assert_eq!(event_text(&json!({"text": "hi", "secret": "x"})), Some("hi".into()));
        assert_eq!(event_text(&json!({"other": 1})), None);
        let long = "a".repeat(5_000);
        assert_eq!(event_text(&json!({"text": long})).unwrap().len(), MAX_LINE);
    }
}
