//! Background pollers that turn the SIVART API's state into the three IPC event channels.
//! Display only: nothing here can start, approve or change anything.

use crate::api::Api;
use crate::model::{McpServerStatusEvent, McpTool, StateTransitionEvent, StdoutEvent};
use serde_json::Value;
use std::collections::HashMap;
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

/// Text to show for an event: only an explicit string field, capped. Never the whole payload.
pub fn event_text(payload: &Value) -> Option<String> {
    let text = ["text", "message", "summary", "status"]
        .iter()
        .find_map(|k| payload.get(*k).and_then(Value::as_str))?;
    Some(text.chars().take(MAX_LINE).collect())
}

pub fn spawn_all(app: AppHandle, api: Arc<Api>) -> Vec<tauri::async_runtime::JoinHandle<()>> {
    vec![
        tauri::async_runtime::spawn(poll_runs(app.clone(), api.clone())),
        tauri::async_runtime::spawn(poll_status(app, api)),
    ]
}

async fn poll_runs(app: AppHandle, api: Arc<Api>) {
    let mut seen: HashMap<String, String> = HashMap::new();
    let mut streaming: HashMap<String, tauri::async_runtime::JoinHandle<()>> = HashMap::new();
    loop {
        if let Ok(Value::Array(runs)) = api.get_json("/runs?limit=20").await {
            for run in runs {
                let (Some(id), Some(status)) = (
                    run.get("id").and_then(Value::as_str),
                    run.get("status").and_then(Value::as_str),
                ) else {
                    continue;
                };
                if seen.get(id).map(String::as_str) == Some(status) {
                    continue;
                }
                seen.insert(id.to_string(), status.to_string());
                if let Some((stage, mapped)) = map_status(status) {
                    let _ = app.emit(
                        "agent://state-transition",
                        StateTransitionEvent {
                            run_id: id.to_string(),
                            stage: Some(stage),
                            status: mapped,
                            at: run.get("created_at").and_then(Value::as_str).unwrap_or("").to_string(),
                        },
                    );
                }
                if status == "running" && !streaming.contains_key(id) {
                    streaming.insert(
                        id.to_string(),
                        tauri::async_runtime::spawn(stream_run(app.clone(), api.clone(), id.to_string())),
                    );
                }
            }
        }
        streaming.retain(|_, h| !h.inner().is_finished());
        tokio::time::sleep(Duration::from_secs(2)).await;
    }
}

async fn stream_run(app: AppHandle, api: Arc<Api>, run_id: String) {
    let Ok(mut resp) = api.open_events(&run_id, 0).await else { return };
    let mut buf = String::new();
    while let Ok(Some(chunk)) = resp.chunk().await {
        buf.push_str(&String::from_utf8_lossy(&chunk));
        while let Some(end) = buf.find("\n\n") {
            let frame: String = buf.drain(..end + 2).collect();
            let Some((name, payload)) = parse_frame(&frame) else { continue };
            if name == "end" {
                return;
            }
            let stream = if payload.get("kind").and_then(Value::as_str) == Some("error") {
                "stderr"
            } else {
                "stdout"
            };
            if let Some(text) = payload.get("payload").and_then(event_text) {
                let _ = app.emit(
                    "agent://stdout",
                    StdoutEvent { run_id: run_id.clone(), stream, text: format!("{text}\n") },
                );
            }
        }
        if buf.len() > 1_000_000 {
            return; // a frame this large is not ours; give up rather than grow without bound
        }
    }
}

async fn poll_status(app: AppHandle, api: Arc<Api>) {
    loop {
        let started = Instant::now();
        let skills = api.get_json("/skills").await;
        let latency = started.elapsed().as_millis() as u64;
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
    fn event_text_takes_only_string_fields_and_caps_length() {
        assert_eq!(event_text(&json!({"text": "hi", "secret": "x"})), Some("hi".into()));
        assert_eq!(event_text(&json!({"other": 1})), None);
        let long = "a".repeat(5_000);
        assert_eq!(event_text(&json!({"text": long})).unwrap().len(), MAX_LINE);
    }
}
