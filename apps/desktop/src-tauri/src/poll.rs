//! Background pollers that turn the SIVART API's state into the three IPC event channels.
//! Display only: nothing here can start, approve or change anything.

use crate::api::Api;
use crate::model::{
    ApprovalsStateEvent, HealthEvent, McpServerStatusEvent, McpTool, PendingApproval, RunListStateEvent,
    RunSummary, StateTransitionEvent, StageEvent, StdoutEvent, WorkerStateEvent,
};
use serde_json::Value;
use std::collections::{HashMap, HashSet};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tauri::{AppHandle, Emitter};

const MAX_LINE: usize = 2_000;

/// Map an API run status onto a UI pipeline node. Skills do not report SPWA stages yet, so this is
/// an approximation: queued ~ SCANNER waiting, running/awaiting ~ WORKER, succeeded ~ AUDITOR done.
pub fn map_status(status: &str) -> Option<(&'static str, &'static str)> {
    match status {
        // Waiting, not working: only a worker moves a run out of `queued`.
        "queued" => Some(("SCANNER", "queued")),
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

/// Drop terminal control characters (C0 except newline and tab, DEL, C1) so model text cannot drive
/// xterm: no screen clears, cursor moves or OSC links. ESC goes, which defuses every escape sequence.
/// A carriage return survives only as part of CRLF.
pub fn strip_controls(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut chars = text.chars().peekable();
    while let Some(c) = chars.next() {
        let keep = match c {
            '\n' | '\t' => true,
            '\r' => chars.peek() == Some(&'\n'),
            c => !c.is_control(),
        };
        if keep {
            out.push(c);
        }
    }
    out
}

/// Text to show for an event: only an explicit string field, capped and stripped of control characters.
/// Never the whole payload.
pub fn event_text(payload: &Value) -> Option<String> {
    let text = ["text", "message", "summary", "reason", "status"]
        .iter()
        .find_map(|k| payload.get(*k).and_then(Value::as_str))?;
    Some(strip_controls(&text.chars().take(MAX_LINE).collect::<String>()))
}

pub fn spawn_all(app: AppHandle, api: Arc<Api>) -> Vec<tauri::async_runtime::JoinHandle<()>> {
    vec![
        tauri::async_runtime::spawn(poll_runs(app.clone(), api.clone())),
        tauri::async_runtime::spawn(poll_approvals(app.clone(), api.clone())),
        tauri::async_runtime::spawn(poll_worker(app.clone(), api.clone())),
        tauri::async_runtime::spawn(poll_status(app, api)),
    ]
}

/// Whether a worker is running, from `GET /status`. Anything that is not a clear answer is
/// `unknown` with a reason code: "absent" tells the owner to start a worker, so it is never a guess.
pub fn worker_state(result: &Result<Value, String>) -> (&'static str, Option<String>) {
    match result {
        Ok(body) => match body.get("worker").and_then(Value::as_str) {
            Some("running") => ("running", None),
            Some("absent") => ("absent", None),
            Some("unknown") => ("unknown", Some("worker_unknown".into())),
            _ => ("unknown", Some("bad_response".into())),
        },
        Err(reason) => ("unknown", Some(reason.clone())),
    }
}

/// Emits `worker://state` whenever the answer changes. Every 10 s is 6 requests a minute, far below
/// the API's budget, and the API itself reuses its answer for a few seconds.
async fn poll_worker(app: AppHandle, api: Arc<Api>) {
    let mut last: Option<WorkerStateEvent> = None;
    loop {
        let (state, reason) = worker_state(&api.get_json("/status").await);
        let event = WorkerStateEvent { state, reason };
        if last.as_ref() != Some(&event) {
            let _ = app.emit("worker://state", event.clone());
            last = Some(event);
        }
        tokio::time::sleep(Duration::from_secs(10)).await;
    }
}

/// The run list, or the reason code it could not be read. An error or a non-array answer must never
/// look like "no runs".
pub fn runs_result(result: &Result<Value, String>) -> Result<Vec<Value>, String> {
    match result {
        Ok(Value::Array(runs)) => Ok(runs.clone()),
        Ok(_) => Err("bad_response".into()),
        Err(reason) => Err(reason.clone()),
    }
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

/// The pending set, or the reason code it could not be read. An error or a non-array answer must
/// never look like "no approvals".
pub fn pending_result(result: &Result<Value, String>) -> Result<Vec<PendingApproval>, String> {
    match result {
        Ok(Value::Array(items)) => Ok(items.iter().filter_map(pending_from).collect()),
        Ok(_) => Err("bad_response".into()),
        Err(reason) => Err(reason.clone()),
    }
}

/// Emits the full pending set whenever it changes, so approved or expired ones drop away, and an
/// `approval://state` event (reason code or null) whenever the poll starts or stops working.
async fn poll_approvals(app: AppHandle, api: Arc<Api>) {
    let mut last: Option<Vec<PendingApproval>> = None;
    let mut last_reason: Option<Option<String>> = None;
    loop {
        let (pending, reason) = match pending_result(&api.get_json("/approvals?status=pending").await) {
            Ok(p) => (Some(p), None),
            Err(r) => (None, Some(r)),
        };
        if last_reason.as_ref() != Some(&reason) {
            let _ = app.emit("approval://state", ApprovalsStateEvent { reason: reason.clone() });
            last_reason = Some(reason);
        }
        if let Some(pending) = pending {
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
    let mut last_reason: Option<Option<String>> = None;
    let mut streamed: HashSet<String> = HashSet::new();
    let mut streams = Streams(Vec::new());
    let mut first_poll = true;
    let resume: Resume = Arc::default();
    loop {
        // Streams that dropped (API restart, 429) pick up after the last event they showed.
        let due: Vec<(String, (u64, u32))> = resume
            .lock()
            .map(|mut m| m.drain().collect())
            .unwrap_or_default();
        for (id, from) in due {
            streams.0.retain(|h| !h.inner().is_finished());
            streams.0.push(tauri::async_runtime::spawn(stream_run(
                app.clone(),
                api.clone(),
                id,
                from,
                resume.clone(),
            )));
        }
        let fetched = runs_result(&api.get_json("/runs?limit=20").await);
        let reason = fetched.as_ref().err().cloned();
        if last_reason.as_ref() != Some(&reason) {
            // Tell the UI when the poll starts or stops working. The last good list stays on screen.
            let _ = app.emit("run://list-state", RunListStateEvent { reason: reason.clone() });
            last_reason = Some(reason);
        }
        if let Ok(runs) = fetched {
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
                        (0, 0),
                        resume.clone(),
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

/// The `id:` (event sequence number) of one SSE frame.
pub fn frame_id(frame: &str) -> Option<u64> {
    frame.lines().find_map(|l| l.strip_prefix("id:")?.trim().parse().ok())
}

const MAX_BUFFER: usize = 1_000_000;

/// `(stage, state, model)` from a stage status event; None for anything else or an unknown value.
pub fn stage_report(payload: &Value) -> Option<(String, String, Option<String>)> {
    let text = |key: &str| payload.get(key).and_then(Value::as_str);
    let (stage, state) = (text("stage")?, text("state")?);
    let known = text("status") == Some("stage")
        && crate::api::STAGES.contains(&stage)
        && ["running", "completed", "failed", "not_run"].contains(&state);
    known.then(|| (stage.to_string(), state.to_string(), text("model").map(str::to_string)))
}

/// Reads one run's SSE bytes, however they are split across chunks, into terminal lines. Pure, so the
/// reconnect logic can be tested without a network.
pub struct StreamState {
    /// Highest event sequence number seen; a reconnect resumes after it.
    pub last_seq: u64,
    /// True once the `end` frame arrived (or the stream was abandoned as hostile): no resume needed.
    pub ended: bool,
    /// Stage reports seen since the caller last drained them.
    pub stages: Vec<(String, String, Option<String>)>,
    buf: Vec<u8>,
    mid_line: bool,
}

impl StreamState {
    pub fn new(after: u64) -> Self {
        Self { last_seq: after, ended: false, stages: Vec::new(), buf: Vec::new(), mid_line: false }
    }

    /// Feed raw bytes; returns the `(stream, text)` pairs to emit.
    pub fn feed(&mut self, chunk: &[u8]) -> Vec<(&'static str, String)> {
        let mut out = Vec::new();
        if self.ended {
            return out;
        }
        self.buf.extend_from_slice(chunk);
        while let Some(end) = self.buf.windows(2).position(|w| w == b"\n\n") {
            let frame_bytes: Vec<u8> = self.buf.drain(..end + 2).collect();
            let frame = String::from_utf8_lossy(&frame_bytes);
            if let Some(seq) = frame_id(&frame) {
                self.last_seq = self.last_seq.max(seq);
            }
            let Some((name, payload)) = parse_frame(&frame) else { continue };
            if name == "end" {
                if self.mid_line {
                    out.push(("stdout", "\n".to_string())); // close the last line of model text
                }
                self.ended = true;
                return out;
            }
            let kind = payload.get("kind").and_then(Value::as_str).unwrap_or("");
            let stream = if kind == "error" { "stderr" } else { "stdout" };
            let report = payload.get("payload").and_then(stage_report);
            let line = report.as_ref().map(|(stage, state, model)| {
                let by = model.as_deref().map(|m| format!(" ({m})")).unwrap_or_default();
                format!("{} {state}{by}", stage.to_lowercase())
            });
            self.stages.extend(report);
            if let Some(text) = line.or_else(|| payload.get("payload").and_then(event_text)) {
                let text = if stream == "stderr" { describe_error(&text) } else { text };
                let (shown, open) = layout_line(kind, &text, self.mid_line);
                self.mid_line = open;
                out.push((stream, shown));
            }
        }
        if self.buf.len() > MAX_BUFFER {
            // a frame this large is not ours; give up rather than grow without bound or retry forever
            self.buf.clear();
            self.ended = true;
        }
        out
    }
}

/// Consecutive reconnects that made no progress before a run's stream is abandoned.
const MAX_STALLED_RETRIES: u32 = 5;

/// What to do after a stream task stops: `None` when the run is done (or hopeless), otherwise the
/// `(last_seq, stalled)` to resume from. A reconnect that gained events resets the stalled count.
pub fn next_resume(prev: (u64, u32), last_seq: u64, ended: bool) -> Option<(u64, u32)> {
    if ended {
        return None;
    }
    let stalled = if last_seq <= prev.0 { prev.1 + 1 } else { 0 };
    (stalled < MAX_STALLED_RETRIES).then_some((last_seq, stalled))
}

/// Runs whose stream stopped early, with where to pick up again.
type Resume = Arc<Mutex<HashMap<String, (u64, u32)>>>;

/// Streams one run from `after`. Records where it stopped in `resume` unless the run ended, so the
/// poller reopens it after an API restart or a dropped connection without repeating lines.
async fn stream_run(app: AppHandle, api: Arc<Api>, run_id: String, from: (u64, u32), resume: Resume) {
    let mut state = StreamState::new(from.0);
    if let Ok(mut resp) = api.open_events(&run_id, from.0).await {
        while !state.ended {
            let Ok(Some(chunk)) = resp.chunk().await else { break };
            for (stream, text) in state.feed(&chunk) {
                let _ = app.emit("agent://stdout", StdoutEvent { run_id: run_id.clone(), stream, text });
            }
            for (stage, state, model) in state.stages.drain(..) {
                let event = StageEvent { run_id: run_id.clone(), stage, state, model };
                let _ = app.emit("agent://stage", event);
            }
        }
    }
    if let Some(next) = next_resume(from, state.last_seq, state.ended) {
        if let Ok(mut map) = resume.lock() {
            map.insert(run_id, next);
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
    fn a_queued_run_is_waiting_not_running() {
        // Only a worker moves a run out of `queued`. Showing it as "running" made the pipeline look
        // stuck at Scanner for ever whenever no worker was started.
        assert_eq!(map_status("queued"), Some(("SCANNER", "queued")));
        assert_eq!(map_status("running"), Some(("WORKER", "running")));
    }

    #[test]
    fn the_worker_state_comes_from_the_status_answer() {
        let answer = |w: &str| Ok(json!({"provider": "p", "is_model": true, "reason": "r", "worker": w}));
        assert_eq!(worker_state(&answer("running")), ("running", None));
        assert_eq!(worker_state(&answer("absent")), ("absent", None));
        assert_eq!(worker_state(&answer("unknown")), ("unknown", Some("worker_unknown".to_string())));
    }

    #[test]
    fn a_status_that_cannot_be_read_is_never_reported_as_no_worker() {
        // "absent" tells the owner to start a worker. A failed, forbidden or odd answer is only
        // "unsure", so it must never become "absent".
        let cases: Vec<Result<Value, String>> = vec![
            Err("unreachable".into()),
            Err("unauthorized".into()),
            Err("server_error".into()),
            Err("rate_limited".into()),
            Ok(json!({"detail": "store_unavailable"})), // an error body is not a status
            Ok(json!([])),
            Ok(Value::Null),
            Ok(json!({"provider": "p"})), // an older API with no `worker` field
            Ok(json!({"worker": "banana"})),
            Ok(json!({"worker": 1})),
            Ok(json!({"worker": null})),
        ];
        for case in cases {
            let (state, reason) = worker_state(&case);
            assert_eq!(state, "unknown", "{case:?}");
            assert!(reason.is_some(), "{case:?} carries a reason code");
        }
    }

    #[test]
    fn a_failed_status_passes_its_reason_code_on_and_a_odd_body_is_bad_response() {
        assert_eq!(
            worker_state(&Err("unauthorized".to_string())),
            ("unknown", Some("unauthorized".to_string()))
        );
        assert_eq!(
            worker_state(&Ok(json!({"worker": "banana"}))),
            ("unknown", Some("bad_response".to_string()))
        );
    }

    #[test]
    fn the_run_list_is_an_array_or_a_reason_never_silently_empty() {
        let list = json!([{"id": "a", "status": "queued"}]);
        assert_eq!(runs_result(&Ok(list)).map(|r| r.len()), Ok(1));
        assert_eq!(runs_result(&Ok(json!([]))).map(|r| r.len()), Ok(0)); // empty is a real answer

        // None of these may look like "no runs".
        assert_eq!(runs_result(&Ok(json!({"detail": "rate limit exceeded"}))), Err("bad_response".into()));
        assert_eq!(runs_result(&Ok(json!("nope"))), Err("bad_response".into()));
        assert_eq!(runs_result(&Ok(Value::Null)), Err("bad_response".into()));
        assert_eq!(runs_result(&Err("rate_limited".into())), Err("rate_limited".into()));
        assert_eq!(runs_result(&Err("unauthorized".into())), Err("unauthorized".into()));
        assert_eq!(runs_result(&Err("unreachable".into())), Err("unreachable".into()));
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
    fn approvals_failure_is_a_reason_code_not_an_empty_list() {
        assert_eq!(pending_result(&Ok(json!([]))), Ok(vec![]));
        assert_eq!(pending_result(&Err("unauthorized".into())), Err("unauthorized".to_string()));
        assert_eq!(pending_result(&Err("unreachable".into())), Err("unreachable".to_string()));
        assert_eq!(pending_result(&Err("http_500".into())), Err("http_500".to_string()));
        assert_eq!(pending_result(&Ok(json!({"detail": "secret body"}))), Err("bad_response".to_string()));
        let ok = pending_result(&Ok(json!([{"id": "a", "tool": "t"}, {"tool": "malformed"}]))).unwrap();
        assert_eq!(ok.len(), 1); // malformed items are skipped, as before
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

    fn frame(seq: u64, kind: &str, text: &str) -> String {
        let data = json!({"kind": kind, "payload": {"text": text}});
        format!("id: {seq}\nevent: {kind}\ndata: {data}\n\n")
    }

    #[test]
    fn frames_split_across_chunks_are_reassembled_and_utf8_survives() {
        let stream = format!("{}{}", frame(1, "commentary", "héllo "), frame(2, "commentary", "world\n"));
        let bytes = stream.as_bytes();
        // cut inside the first frame, inside the multi-byte 'é' and inside the "\n\n" separator
        let cut_e = stream.find('é').unwrap() + 1;
        let cut_sep = stream.find("\n\n").unwrap() + 1;
        let mut s = StreamState::new(0);
        let mut shown = String::new();
        for part in [&bytes[..10], &bytes[10..cut_e], &bytes[cut_e..cut_sep], &bytes[cut_sep..]] {
            shown.extend(s.feed(part).into_iter().map(|(_, t)| t));
        }
        assert_eq!(shown, "héllo world\n");
        assert_eq!(s.last_seq, 2);
        assert!(!s.ended);
    }

    #[test]
    fn end_frame_marks_the_stream_done_and_closes_an_open_line() {
        let mut s = StreamState::new(0);
        s.feed(frame(1, "commentary", "partial").as_bytes());
        let out = s.feed(b"id: 2\nevent: end\ndata: {}\n\n");
        assert_eq!(out, vec![("stdout", "\n".to_string())]);
        assert!(s.ended);
        assert!(s.feed(frame(3, "status", "late").as_bytes()).is_empty());
    }

    #[test]
    fn errors_go_to_stderr_and_a_runaway_frame_is_abandoned() {
        let mut s = StreamState::new(0);
        let out = s.feed(frame(1, "error", "path_denied").as_bytes());
        assert_eq!(out[0].0, "stderr");
        assert!(out[0].1.starts_with("error: path_denied"));
        s.feed(&vec![b'x'; MAX_BUFFER + 1]);
        assert!(s.ended); // not resumed: next_resume(.., ended = true) is None
    }

    #[test]
    fn dropped_streams_resume_after_the_last_seen_event_until_they_stall() {
        // ended: never reopened
        assert_eq!(next_resume((0, 0), 7, true), None);
        // dropped after progress: resume from there, stall count reset
        assert_eq!(next_resume((0, 3), 7, false), Some((7, 0)));
        // dropped with no new events (API still down): count stalls, give up eventually
        assert_eq!(next_resume((7, 0), 7, false), Some((7, 1)));
        assert_eq!(next_resume((7, MAX_STALLED_RETRIES - 2), 7, false), Some((7, MAX_STALLED_RETRIES - 1)));
        assert_eq!(next_resume((7, MAX_STALLED_RETRIES - 1), 7, false), None);
    }

    #[test]
    fn frame_id_reads_the_sequence_number() {
        assert_eq!(frame_id("id: 12\nevent: status\ndata: {}\n\n"), Some(12));
        assert_eq!(frame_id("event: end\ndata: {}\n\n"), None);
        assert_eq!(frame_id("id: nope\n\n"), None);
    }

    #[test]
    fn control_characters_cannot_reach_the_terminal() {
        assert_eq!(strip_controls("\x1b[2J\x1b[H fake succeeded"), "[2J[H fake succeeded");
        // OSC 8 hyperlink: ESC and BEL gone, so it is inert text
        assert_eq!(strip_controls("\x1b]8;;http://evil\x07click\x1b]8;;\x07"), "]8;;http://evilclick]8;;");
        // C1 controls (CSI 0x9b, OSC 0x9d) and DEL, NUL, backspace
        assert_eq!(strip_controls("a\u{9b}2Jb\u{9d}c\u{7f}d\0e\u{8}f"), "a2Jbcdef");
        // layout survives: newline, tab, CRLF; a lone CR (overwrite trick) does not
        assert_eq!(strip_controls("a\tb\nc\r\nd\re"), "a\tb\nc\r\nde");
        assert_eq!(
            event_text(&json!({"text": "\x1b[2Jhi"})).as_deref(),
            Some("[2Jhi")
        );
    }

    #[test]
    fn event_text_takes_only_string_fields_and_caps_length() {
        assert_eq!(event_text(&json!({"text": "hi", "secret": "x"})), Some("hi".into()));
        assert_eq!(event_text(&json!({"other": 1})), None);
        let long = "a".repeat(5_000);
        assert_eq!(event_text(&json!({"text": long})).unwrap().len(), MAX_LINE);
    }

    #[test]
    fn a_stage_event_is_reported_and_shown_as_one_line() {
        let mut s = StreamState::new(0);
        let frame = "id: 4\nevent: status\ndata: {\"kind\":\"status\",\"payload\":{\"status\":\"stage\",\"stage\":\"PLANNER\",\"state\":\"running\",\"model\":\"m:1\"}}\n\n";
        assert_eq!(s.feed(frame.as_bytes()), vec![("stdout", "planner running (m:1)\n".to_string())]);
        assert_eq!(s.stages, vec![("PLANNER".to_string(), "running".to_string(), Some("m:1".to_string()))]);
    }

    #[test]
    fn a_stage_that_did_not_run_is_forwarded() {
        let mut s = StreamState::new(0);
        let frame = "id: 2\nevent: status\ndata: {\"kind\":\"status\",\"payload\":{\"status\":\"stage\",\"stage\":\"WORKER\",\"state\":\"not_run\",\"model\":null}}\n\n";
        assert_eq!(s.feed(frame.as_bytes()), vec![("stdout", "worker not_run\n".to_string())]);
        assert_eq!(s.stages, vec![("WORKER".to_string(), "not_run".to_string(), None)]);
    }

    #[test]
    fn an_unknown_stage_is_not_forwarded() {
        let mut s = StreamState::new(0);
        let frame = "id: 1\nevent: status\ndata: {\"kind\":\"status\",\"payload\":{\"status\":\"stage\",\"stage\":\"BOSS\",\"state\":\"running\"}}\n\n";
        s.feed(frame.as_bytes());
        assert!(s.stages.is_empty());
    }
}
