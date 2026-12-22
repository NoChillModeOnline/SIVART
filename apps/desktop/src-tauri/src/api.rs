//! Thin client for the local SIVART owner API. Every side effect (start, cancel, approve) goes
//! through the API's own policy layer; nothing here executes anything. Errors are short reason
//! codes only: never response bodies, tokens or request arguments.

use reqwest::{header, Client, Method, RequestBuilder, Response};
use serde_json::{json, Value};
use std::time::Duration;

const CSRF_HEADER: &str = "X-SIVART-CSRF";
pub const DEFAULT_BASE: &str = "http://127.0.0.1:8000";

/// The owner token is only ever sent to this machine. Anything else is refused.
pub fn validate_base(url: &str) -> Result<String, &'static str> {
    let rest = url.strip_prefix("http://").ok_or("base_not_loopback_http")?;
    let authority = rest.split('/').next().unwrap_or("");
    if authority.contains('@') {
        return Err("base_not_loopback_http");
    }
    let host = if let Some(v6) = authority.strip_prefix('[') {
        v6.split(']').next().unwrap_or("")
    } else {
        authority.split(':').next().unwrap_or("")
    };
    match host {
        "127.0.0.1" | "localhost" | "::1" => Ok(url.trim_end_matches('/').to_string()),
        _ => Err("base_not_loopback_http"),
    }
}

/// Ids go into URL paths; allow only what a UUID contains.
pub fn is_id(id: &str) -> bool {
    !id.is_empty() && id.len() <= 64 && id.chars().all(|c| c.is_ascii_hexdigit() || c == '-')
}

pub fn status_reason(status: u16) -> String {
    match status {
        401 | 403 => "unauthorized".into(),
        404 => "not_found".into(),
        422 => "invalid_input".into(),
        429 => "rate_limited".into(),
        s => format!("http_{s}"),
    }
}

/// Reason codes the API's calendar and sign-in routes put in an error body as `{"detail": "<code>"}`.
/// Only these exact strings ever pass through; nothing else from a body is read or forwarded.
pub const DETAIL_CODES: &[&str] = &[
    "store_unavailable",
    "unknown_connection",
    "unknown_calendar",
    "outlook_not_configured",
    "google_not_configured",
    "sign_in_unavailable",
    "sign_in_start_failed",
    "sign_out_failed",
    "reconnect_not_supported",
    "demo_disabled",
    "invalid_month",
    "unknown_model",
    "choice_unavailable",
    "unknown_work_order",
    "not_awaiting_approval",
    "approval_pending",
    "unknown_approval",
    "not_cancellable",
    "not_reconcilable",
    "too_recent",
    "conflict",
];

/// The actions the API has on a work order. Anything else is refused before a request is made.
pub const WORK_ORDER_ACTIONS: &[&str] = &["execute", "cancel", "reconcile"];

/// The most of an error body that is read. A longer body is cut, fails to parse and is ignored.
pub const MAX_ERROR_BODY: usize = 512;

/// Statuses whose body may carry a listed code. A 401 never does: it always means "sign in again".
fn status_carries_code(status: u16) -> bool {
    matches!(status, 403 | 404 | 409 | 422 | 503)
}

/// The reason for a failed request: a listed server code on a status that carries one, else the
/// status alone. Free text in a body is never forwarded.
pub fn reason_for(status: u16, body: &[u8]) -> String {
    if status_carries_code(status) {
        let code = serde_json::from_slice::<Value>(body)
            .ok()
            .and_then(|v| v.get("detail").and_then(Value::as_str).map(str::to_string))
            .filter(|d| DETAIL_CODES.contains(&d.as_str()));
        if let Some(code) = code {
            return code;
        }
    }
    status_reason(status)
}

/// The local model servers the API knows (`Runtime` in `packages/runtime/local_models.py`).
pub const RUNTIMES: &[&str] = &["ollama", "lmstudio", "llamacpp", "jan"];

/// A model pick: a known runtime and a plain model name. The API re-checks it against what it detects.
pub fn model_pick(runtime: &str, model: &str) -> Result<Value, String> {
    let ok = !model.is_empty() && model.chars().count() <= 200 && !model.chars().any(char::is_control);
    if !RUNTIMES.contains(&runtime) || !ok {
        return Err("invalid_model".into());
    }
    Ok(json!({ "runtime": runtime, "model": model }))
}

/// The four DAG stages (`STAGES` in `packages/runtime/provider.py`).
pub const STAGES: &[&str] = &["SCANNER", "PLANNER", "WORKER", "AUDITOR"];

/// The selection path, for the whole app or for one known stage.
pub fn selection_path(stage: Option<&str>) -> Result<String, String> {
    match stage {
        None => Ok("/models/selection".into()),
        Some(s) if STAGES.contains(&s) => Ok(format!("/models/selection?stage={s}")),
        Some(_) => Err("invalid_model".into()),
    }
}

/// The longest label the API accepts (`MAX_LABEL_LENGTH`).
pub const MAX_LABEL_LENGTH: usize = 80;
/// The longest idempotency key the API accepts.
pub const MAX_KEY_LENGTH: usize = 64; // the API refuses longer refresh keys

fn printable(text: &str) -> bool {
    text.chars().all(|c| !c.is_control())
}

/// A label for a demo account: trimmed, printable, 1 to `MAX_LABEL_LENGTH` characters.
pub fn demo_label(raw: &str) -> Result<String, String> {
    let label = raw.trim();
    if label.is_empty() || label.chars().count() > MAX_LABEL_LENGTH || !printable(label) {
        return Err("invalid_input".into());
    }
    Ok(label.to_string())
}

/// An idempotency key: trimmed, printable, 1 to `MAX_KEY_LENGTH` characters, no ':'.
pub fn sync_key(raw: &str) -> Result<String, String> {
    let key = raw.trim();
    if key.is_empty() || key.chars().count() > MAX_KEY_LENGTH || !printable(key) || key.contains(':') {
        return Err("invalid_input".into());
    }
    Ok(key.to_string())
}

/// A calendar month, "YYYY-MM" with a real month: the only thing put into a month path.
pub fn month_key(raw: &str) -> Result<String, String> {
    let ok = raw.len() == 7
        && raw.as_bytes()[4] == b'-'
        && raw[..4].chars().all(|c| c.is_ascii_digit())
        && raw[5..].chars().all(|c| c.is_ascii_digit())
        && matches!(raw[5..].parse::<u8>(), Ok(1..=12));
    if ok { Ok(raw.to_string()) } else { Err("invalid_input".into()) }
}

/// The largest recording sent for transcription; the API enforces the same cap.
pub const MAX_AUDIO_BYTES: usize = 2_000_000;

/// The most text sent to the speech server, and the most audio taken back from it.
pub const MAX_SPEECH_CHARS: usize = 3_000; // Chatterbox refuses more; the API enforces the same cap
pub const MAX_SPEECH_AUDIO: usize = 20_000_000; // WAV is about 48 KB/s

/// Reason codes for the voice route. 404 means the API has voice input switched off.
pub fn voice_reason(status: u16) -> String {
    match status {
        404 => "voice_off".into(),
        413 => "audio_too_long".into(),
        415 => "unsupported_media".into(),
        422 => "audio_invalid".into(),
        503 => "model_missing".into(),
        502 => "tts_failed".into(),
        _ => status_reason(status),
    }
}

/// A recording's media type, or None if it is not a plain `audio/...` type. Only the type and a
/// codecs parameter are allowed through, so nothing odd is forwarded in a header.
pub fn audio_type(raw: &str) -> Option<String> {
    let t = raw.trim().to_ascii_lowercase();
    let ok = t.len() <= 80
        && t.starts_with("audio/")
        && t.chars().all(|c| c.is_ascii_alphanumeric() || "/+-.;=, ".contains(c));
    ok.then_some(t)
}

pub struct Api {
    http: Client,
    base: String,
}

impl Api {
    pub fn new(base: &str) -> Result<Self, String> {
        let base = validate_base(base)?;
        let http = Client::builder()
            .cookie_store(true) // the session cookie lives in memory only
            .redirect(reqwest::redirect::Policy::none())
            .connect_timeout(Duration::from_secs(5))
            .build()
            .map_err(|_| "client_build_failed".to_string())?;
        Ok(Self { http, base })
    }

    fn req(&self, method: Method, path: &str) -> RequestBuilder {
        let mut r = self.http.request(method.clone(), format!("{}{}", self.base, path));
        if method != Method::GET {
            r = r.header(CSRF_HEADER, "1");
        }
        r
    }

    async fn send(rb: RequestBuilder, timeout: Option<Duration>) -> Result<Response, String> {
        let rb = match timeout {
            Some(t) => rb.timeout(t),
            None => rb,
        };
        let resp = rb.send().await.map_err(|_| "unreachable".to_string())?;
        if resp.status().is_success() {
            return Ok(resp);
        }
        let status = resp.status().as_u16();
        Err(reason_for(status, &Self::error_body(resp, status).await))
    }

    /// At most `MAX_ERROR_BODY` bytes of an error body, and only for statuses that can carry a code.
    async fn error_body(mut resp: Response, status: u16) -> Vec<u8> {
        let mut buf: Vec<u8> = Vec::new();
        if !status_carries_code(status) {
            return buf;
        }
        while let Ok(Some(chunk)) = resp.chunk().await {
            buf.extend_from_slice(&chunk);
            if buf.len() >= MAX_ERROR_BODY {
                buf.truncate(MAX_ERROR_BODY);
                break;
            }
        }
        buf
    }

    const SHORT: Option<Duration> = Some(Duration::from_secs(10));

    pub async fn login(&self, token: &str) -> Result<(), String> {
        let rb = self
            .req(Method::POST, "/session")
            .header(header::AUTHORIZATION, format!("Bearer {token}"));
        Self::send(rb, Self::SHORT).await.map(|_| ())
    }

    /// Revokes every session server-side, not just this client's cookie.
    pub async fn logout(&self) -> Result<(), String> {
        Self::send(self.req(Method::DELETE, "/session"), Self::SHORT)
            .await
            .map(|_| ())
    }

    pub async fn get_json(&self, path: &str) -> Result<Value, String> {
        let resp = Self::send(self.req(Method::GET, path), Self::SHORT).await?;
        resp.json().await.map_err(|_| "bad_response".to_string())
    }

    /// GET a text body, reading at most `cap` bytes. Returns (text, truncated).
    pub async fn get_text(&self, path: &str, cap: usize) -> Result<(String, bool), String> {
        let mut resp = Self::send(self.req(Method::GET, path), Self::SHORT).await?;
        let mut buf: Vec<u8> = Vec::new();
        while let Some(chunk) = resp.chunk().await.map_err(|_| "unreachable".to_string())? {
            buf.extend_from_slice(&chunk);
            if buf.len() > cap {
                buf.truncate(cap);
                return Ok((String::from_utf8_lossy(&buf).into_owned(), true));
            }
        }
        Ok((String::from_utf8_lossy(&buf).into_owned(), false))
    }

    /// One call to the API with an optional JSON body; the answer must be a JSON document.
    async fn call(&self, method: Method, path: &str, body: Option<Value>) -> Result<Value, String> {
        self.call_within(method, path, body, Self::SHORT).await
    }

    async fn call_within(
        &self,
        method: Method,
        path: &str,
        body: Option<Value>,
        timeout: Option<Duration>,
    ) -> Result<Value, String> {
        let mut rb = self.req(method, path);
        if let Some(b) = body {
            rb = rb.json(&b);
        }
        let resp = Self::send(rb, timeout).await?;
        resp.json().await.map_err(|_| "bad_response".to_string())
    }

    /// The API's base address, for showing the owner where to open the web app.
    pub fn base(&self) -> &str {
        &self.base
    }

    pub async fn integrations_status(&self) -> Result<Value, String> {
        self.get_json("/calendar/providers").await
    }

    pub async fn calendar_accounts(&self) -> Result<Value, String> {
        self.get_json("/calendar/connections").await
    }

    pub async fn calendar_list(&self, account_id: &str) -> Result<Value, String> {
        if !is_id(account_id) {
            return Err("invalid_id".into());
        }
        self.get_json(&format!("/calendar/connections/{account_id}/calendars")).await
    }

    /// One account's stored month. The API fetches a stale month itself, through its gate.
    pub async fn calendar_month(&self, month: &str, account_id: &str) -> Result<Value, String> {
        if !is_id(account_id) {
            return Err("invalid_id".into());
        }
        let month = month_key(month)?;
        let path = format!("/calendar/months/{month}?connection_id={account_id}");
        // the server waits up to 20 s for a slow provider before it answers from the stored month
        self.call_within(Method::GET, &path, None, Some(Duration::from_secs(30))).await
    }

    /// Recent work orders, newest first. Filtering by status happens in the view.
    pub async fn work_orders(&self) -> Result<Value, String> {
        self.get_json("/workorders?limit=100").await
    }

    pub async fn work_order(&self, id: &str) -> Result<Value, String> {
        if !is_id(id) {
            return Err("invalid_id".into());
        }
        self.get_json(&format!("/workorders/{id}")).await
    }

    /// Execute, cancel or reconcile one work order. The server decides whether it is allowed.
    pub async fn work_order_action(&self, id: &str, action: &str) -> Result<Value, String> {
        if !is_id(id) {
            return Err("invalid_id".into());
        }
        if !WORK_ORDER_ACTIONS.contains(&action) {
            return Err("invalid_input".into());
        }
        // execute runs the step and reads it back, so it may take longer than a normal call
        self.call_within(
            Method::POST,
            &format!("/workorders/{id}/{action}"),
            None,
            Some(Duration::from_secs(30)),
        )
        .await
    }

    pub async fn set_calendar_enabled(
        &self,
        account_id: &str,
        calendar_id: &str,
        enabled: bool,
    ) -> Result<Value, String> {
        if !is_id(account_id) || !is_id(calendar_id) {
            return Err("invalid_id".into());
        }
        let path = format!("/calendar/connections/{account_id}/calendars/{calendar_id}");
        self.call(Method::PATCH, &path, Some(json!({ "enabled": enabled }))).await
    }

    /// Ask the API to refresh one account's month. The key is the caller's, one per press.
    pub async fn refresh_account(&self, account_id: &str, month: &str, key: &str) -> Result<Value, String> {
        if !is_id(account_id) {
            return Err("invalid_id".into());
        }
        let month = month_key(month)?;
        let key = sync_key(key)?;
        let path = format!("/calendar/months/{month}/refresh");
        let body = json!({ "idempotency_key": key, "connection_ids": [account_id] });
        // the server waits up to 20 s for a slow provider before answering `pending`
        self.call_within(Method::POST, &path, Some(body), Some(Duration::from_secs(30))).await
    }

    pub async fn remove_account(&self, account_id: &str) -> Result<Value, String> {
        if !is_id(account_id) {
            return Err("invalid_id".into());
        }
        let path = format!("/calendar/connections/{account_id}");
        self.call(Method::DELETE, &path, None).await
    }

    pub async fn create_demo_account(&self, label: &str, key: &str) -> Result<Value, String> {
        let label = demo_label(label)?;
        let key = sync_key(key)?;
        let body = json!({ "label": label, "idempotency_key": key });
        self.call(Method::POST, "/calendar/demo-connections", Some(body)).await
    }

    pub async fn local_models(&self) -> Result<Value, String> {
        self.get_json("/models").await
    }

    pub async fn choose_model(&self, runtime: &str, model: &str, stage: Option<&str>) -> Result<Value, String> {
        let body = model_pick(runtime, model)?;
        self.call(Method::PUT, &selection_path(stage)?, Some(body)).await
    }

    pub async fn clear_model(&self, stage: Option<&str>) -> Result<Value, String> {
        self.call(Method::DELETE, &selection_path(stage)?, None).await
    }

    pub async fn create_run(&self, skill_id: &str, input: &Value) -> Result<Value, String> {
        let rb = self
            .req(Method::POST, "/runs")
            .json(&json!({ "skill_id": skill_id, "input": input }));
        let resp = Self::send(rb, Self::SHORT).await?;
        resp.json().await.map_err(|_| "bad_response".to_string())
    }

    pub async fn stop_all(&self) -> Result<(), String> {
        Self::send(self.req(Method::POST, "/runs/stop-all"), Self::SHORT)
            .await
            .map(|_| ())
    }

    pub async fn decide(&self, id: &str, approve: bool) -> Result<(), String> {
        if !is_id(id) {
            return Err("invalid_id".into());
        }
        Self::send(self.decide_request(id, approve), Self::SHORT).await.map(|_| ())
    }

    /// Cookie jar (client) plus CSRF header; never the bearer, which only `login` sends.
    fn decide_request(&self, id: &str, approve: bool) -> RequestBuilder {
        let verb = if approve { "approve" } else { "deny" };
        self.req(Method::POST, &format!("/approvals/{id}/{verb}"))
    }

    /// Send one recording to the local speech-to-text route and return the words. The text is
    /// untrusted input, like typed text. The audio is not stored or logged here.
    pub async fn transcribe(&self, audio: Vec<u8>, media_type: &str) -> Result<String, String> {
        let media_type = audio_type(media_type).ok_or("unsupported_media")?;
        if audio.is_empty() {
            return Err("audio_invalid".into());
        }
        if audio.len() > MAX_AUDIO_BYTES {
            return Err("audio_too_long".into());
        }
        let rb = self
            .req(Method::POST, "/voice/transcribe")
            .header(header::CONTENT_TYPE, media_type)
            .body(audio);
        let resp = rb
            .timeout(Duration::from_secs(120)) // the first request also loads the model
            .send()
            .await
            .map_err(|_| "unreachable".to_string())?;
        if !resp.status().is_success() {
            return Err(voice_reason(resp.status().as_u16()));
        }
        let body: Value = resp.json().await.map_err(|_| "bad_response".to_string())?;
        body.get("text")
            .and_then(Value::as_str)
            .map(str::to_string)
            .ok_or_else(|| "bad_response".to_string())
    }

    /// Turn text into WAV audio through the API's local speech server. The text is only spoken,
    /// never acted on. Returns the audio bytes, capped.
    pub async fn speak(&self, text: &str) -> Result<Vec<u8>, String> {
        if text.trim().is_empty() || text.chars().count() > MAX_SPEECH_CHARS {
            return Err("invalid_input".into());
        }
        let rb = self.req(Method::POST, "/voice/speak").json(&json!({ "text": text }));
        let mut resp = rb
            .timeout(Duration::from_secs(90))
            .send()
            .await
            .map_err(|_| "unreachable".to_string())?;
        if !resp.status().is_success() {
            return Err(voice_reason(resp.status().as_u16()));
        }
        let mut audio: Vec<u8> = Vec::new();
        while let Some(chunk) = resp.chunk().await.map_err(|_| "unreachable".to_string())? {
            audio.extend_from_slice(&chunk);
            if audio.len() > MAX_SPEECH_AUDIO {
                return Err("tts_failed".into());
            }
        }
        if audio.is_empty() {
            return Err("tts_failed".into());
        }
        Ok(audio)
    }

    /// Open the run's SSE stream. No timeout: it stays open until the run ends.
    pub async fn open_events(&self, run_id: &str, after: u64) -> Result<Response, String> {
        if !is_id(run_id) {
            return Err("invalid_id".into());
        }
        Self::send(
            self.req(Method::GET, &format!("/runs/{run_id}/events?after={after}")),
            None,
        )
        .await
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn base_must_be_loopback_http() {
        for ok in ["http://127.0.0.1:8000", "http://localhost:8000/", "http://[::1]:8000"] {
            assert!(validate_base(ok).is_ok(), "{ok}");
        }
        for bad in [
            "https://127.0.0.1:8000",
            "http://example.com",
            "http://127.0.0.1.evil.com",
            "http://user@127.0.0.1",
            "http://127.0.0.1@evil.com",
            "ftp://127.0.0.1",
            "",
        ] {
            assert!(validate_base(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn a_bad_work_order_request_is_refused_before_any_request() {
        let api = Api::new("http://127.0.0.1:9").unwrap(); // a sent request would say "unreachable"
        let id = "3f2a9c1e-0000-4000-8000-123456789abc";
        let act = |i: &str, a: &str| tauri::async_runtime::block_on(api.work_order_action(i, a));
        assert_eq!(act("../x", "cancel"), Err("invalid_id".to_string()));
        for bad in ["", "approve", "EXECUTE", "execute/../x", "cancel?x=1"] {
            assert_eq!(act(id, bad), Err("invalid_input".to_string()), "{bad}");
        }
        assert_eq!(tauri::async_runtime::block_on(api.work_order("a/b")), Err("invalid_id".to_string()));
        // a good one does reach the network (nothing listens on port 9)
        assert_eq!(act(id, "reconcile"), Err("unreachable".to_string()));
    }

    #[test]
    fn work_order_reason_codes_pass_only_on_listed_statuses() {
        for code in ["too_recent", "not_cancellable", "not_awaiting_approval", "unknown_work_order"] {
            let body = format!("{{\"detail\": \"{code}\"}}");
            assert_eq!(reason_for(409, body.as_bytes()), code);
            assert_eq!(reason_for(401, body.as_bytes()), "unauthorized"); // a 401 never carries one
        }
        assert_eq!(reason_for(404, br#"{"detail": "unknown_work_order"}"#), "unknown_work_order");
        assert_eq!(reason_for(409, br#"{"detail": "/home/me/secret.txt"}"#), "http_409"); // free text never passes
    }

    #[test]
    fn ids_cannot_escape_the_path() {
        assert!(is_id("3f2a9c1e-0000-4000-8000-123456789abc"));
        for bad in ["", "../x", "a/b", "a?b", "a b", "zz", &"a".repeat(65)] {
            assert!(!is_id(bad), "{bad}");
        }
    }

    #[test]
    fn voice_errors_are_short_reason_codes() {
        assert_eq!(voice_reason(404), "voice_off");
        assert_eq!(voice_reason(413), "audio_too_long");
        assert_eq!(voice_reason(415), "unsupported_media");
        assert_eq!(voice_reason(422), "audio_invalid");
        assert_eq!(voice_reason(503), "model_missing");
        assert_eq!(voice_reason(401), "unauthorized");
        assert_eq!(voice_reason(429), "rate_limited");
    }

    #[test]
    fn only_plain_audio_types_are_forwarded() {
        assert_eq!(audio_type("audio/webm;codecs=opus").as_deref(), Some("audio/webm;codecs=opus"));
        assert_eq!(audio_type(" Audio/OGG ").as_deref(), Some("audio/ogg"));
        for bad in ["", "application/json", "text/html", "audio/webm\r\nX-Evil: 1", "video/webm", &format!("audio/{}", "a".repeat(80))] {
            assert!(audio_type(bad).is_none(), "{bad:?}");
        }
    }

    #[test]
    fn a_bad_recording_is_refused_before_any_request() {
        // Nothing listens on port 9, so a request that was sent would say "unreachable".
        let api = Api::new("http://127.0.0.1:9").unwrap();
        let run = |audio: Vec<u8>, kind: &'static str| tauri::async_runtime::block_on(api.transcribe(audio, kind));
        assert_eq!(run(vec![1], "text/plain"), Err("unsupported_media".to_string()));
        assert_eq!(run(vec![], "audio/webm"), Err("audio_invalid".to_string()));
        assert_eq!(run(vec![0; MAX_AUDIO_BYTES + 1], "audio/webm"), Err("audio_too_long".to_string()));
    }

    #[test]
    fn bad_speech_text_is_refused_before_any_request() {
        let api = Api::new("http://127.0.0.1:9").unwrap(); // a sent request would say "unreachable"
        let run = |t: &str| tauri::async_runtime::block_on(api.speak(t));
        assert_eq!(run(""), Err("invalid_input".to_string()));
        assert_eq!(run("   \n"), Err("invalid_input".to_string()));
        assert_eq!(run(&"a".repeat(MAX_SPEECH_CHARS + 1)), Err("invalid_input".to_string()));
        assert_eq!(run("hello"), Err("unreachable".to_string())); // valid text does reach the network
        assert_eq!(voice_reason(502), "tts_failed");
    }

    #[test]
    fn decisions_carry_csrf_and_never_the_bearer() {
        let api = Api::new("http://127.0.0.1:9").unwrap();
        for approve in [true, false] {
            let r = api.decide_request("3f2a-1", approve).build().unwrap();
            assert_eq!(r.method(), Method::POST);
            assert_eq!(r.headers().get(CSRF_HEADER).unwrap(), "1");
            assert!(r.headers().get(header::AUTHORIZATION).is_none());
            assert!(r.url().path().ends_with(if approve { "/approve" } else { "/deny" }));
        }
        // login is the only request that sends the bearer
        let login = api.req(Method::POST, "/session").header(header::AUTHORIZATION, "Bearer t").build().unwrap();
        assert!(login.headers().get(header::AUTHORIZATION).is_some());
    }

    #[test]
    fn reasons_never_carry_bodies() {
        assert_eq!(status_reason(401), "unauthorized");
        assert_eq!(status_reason(429), "rate_limited");
        assert_eq!(status_reason(500), "http_500");
    }

    // --- reason_for: a server `detail` passes only from a fixed list, only on some statuses ---

    fn body(detail: &str) -> Vec<u8> {
        format!(r#"{{"detail":"{detail}"}}"#).into_bytes()
    }

    #[test]
    fn a_listed_code_passes_on_the_statuses_that_carry_one() {
        for status in [403u16, 404, 409, 422, 503] {
            assert_eq!(reason_for(status, &body("store_unavailable")), "store_unavailable", "{status}");
        }
        for code in DETAIL_CODES {
            assert_eq!(reason_for(409, &body(code)), *code);
        }
    }

    #[test]
    fn a_model_pick_needs_a_known_runtime_and_a_plain_name() {
        assert!(model_pick("ollama", "qwen3.6:35b-a3b").is_ok());
        for (r, m) in [("shell", "m"), ("ollama", ""), ("ollama", "a
b"), ("jan", &"x".repeat(201))] {
            assert_eq!(model_pick(r, m).unwrap_err(), "invalid_model");
        }
    }

    #[test]
    fn free_text_never_becomes_a_reason() {
        for text in ["rate limit exceeded", "boom: Traceback", "x\r\ny", "", "Sync_In_Progress", "sync_in_progress "] {
            assert_eq!(reason_for(409, &body(text)), "http_409", "{text:?}");
        }
        assert_eq!(reason_for(404, &body("who_knows")), "not_found"); // code-shaped but unlisted
        assert_eq!(reason_for(503, &body("something_else")), "http_503");
        assert_eq!(reason_for(422, &body("nope")), "invalid_input");
    }

    #[test]
    fn a_prefix_or_extension_of_a_listed_code_does_not_match() {
        for text in ["sync_in_progress_now", "sync_in", "unknown_account2", "xunknown_account"] {
            assert_eq!(reason_for(404, &body(text)), "not_found", "{text}");
        }
    }

    #[test]
    fn a_401_is_always_unauthorized_whatever_the_body_says() {
        for code in DETAIL_CODES {
            assert_eq!(reason_for(401, &body(code)), "unauthorized");
        }
    }

    #[test]
    fn statuses_that_carry_no_code_ignore_the_body() {
        for status in [200u16, 400, 429, 500, 502] {
            assert_eq!(reason_for(status, &body("store_unavailable")), status_reason(status));
        }
        assert_eq!(reason_for(429, &body("rate limit exceeded")), "rate_limited");
    }

    #[test]
    fn odd_bodies_fall_back_to_the_status() {
        let huge = format!(r#"{{"detail":"store_unavailable","pad":"{}"}}"#, "a".repeat(2000));
        let cut = &huge.as_bytes()[..MAX_ERROR_BODY]; // what send() reads: truncated, not valid JSON
        for odd in [&b""[..], b"not json", b"[]", b"null", b"{}", br#"{"detail":["store_unavailable"]}"#, br#"{"detail":{"x":1}}"#, br#"{"detail":null}"#, cut] {
            assert_eq!(reason_for(409, odd), "http_409", "{:?}", String::from_utf8_lossy(odd));
        }
    }

    #[test]
    fn the_allowlist_holds_only_code_shaped_names() {
        for code in DETAIL_CODES {
            assert!(!code.is_empty() && code.len() <= 40, "{code}");
            assert!(code.chars().all(|c| c.is_ascii_lowercase() || c == '_'), "{code}");
        }
    }

    // --- inputs are checked before any request ---

    #[test]
    fn labels_are_trimmed_printable_and_short() {
        assert_eq!(demo_label("  Work  ").as_deref(), Ok("Work"));
        assert_eq!(demo_label(&"a".repeat(MAX_LABEL_LENGTH)).map(|l| l.len()), Ok(MAX_LABEL_LENGTH));
        for bad in ["", "   ", "a\nb", "a\tb", "\u{7}", &"a".repeat(MAX_LABEL_LENGTH + 1)] {
            assert_eq!(demo_label(bad), Err("invalid_input".to_string()), "{bad:?}");
        }
    }

    #[test]
    fn idempotency_keys_are_one_to_64_printable_characters_and_months_are_real() {
        assert!(sync_key("3f2a9c1e-0000-4000-8000-123456789abc").is_ok());
        assert!(sync_key(&"k".repeat(64)).is_ok());
        assert!(month_key("2026-11").is_ok());
        for bad in ["2026-00", "2026-1", "26-11", "2026/11", "../../x"] {
            assert_eq!(month_key(bad), Err("invalid_input".to_string()), "{bad:?}");
        }
        for bad in ["", "   ", "a\nb", "a:b", &"k".repeat(65)] {
            assert_eq!(sync_key(bad), Err("invalid_input".to_string()), "{bad:?}");
        }
    }

    #[test]
    fn bad_calendar_inputs_are_refused_before_any_request() {
        let api = Api::new("http://127.0.0.1:9").unwrap(); // a sent request would say "unreachable"
        let run = |f: std::pin::Pin<Box<dyn std::future::Future<Output = Result<Value, String>> + '_>>| tauri::async_runtime::block_on(f);
        let bad = "../x";
        assert_eq!(run(Box::pin(api.calendar_list(bad))), Err("invalid_id".to_string()));
        assert_eq!(run(Box::pin(api.set_calendar_enabled(bad, "3f2a", true))), Err("invalid_id".to_string()));
        assert_eq!(run(Box::pin(api.set_calendar_enabled("3f2a", bad, true))), Err("invalid_id".to_string()));
        assert_eq!(run(Box::pin(api.refresh_account(bad, "2026-11", "key"))), Err("invalid_id".to_string()));
        assert_eq!(run(Box::pin(api.refresh_account("3f2a", "2026-11", ""))), Err("invalid_input".to_string()));
        assert_eq!(run(Box::pin(api.refresh_account("3f2a", "2026-13", "key"))), Err("invalid_input".to_string()));
        assert_eq!(run(Box::pin(api.refresh_account("3f2a", "../../x", "key"))), Err("invalid_input".to_string()));
        assert_eq!(run(Box::pin(api.refresh_account("3f2a", "2026-11", "a:b"))), Err("invalid_input".to_string()));
        assert_eq!(run(Box::pin(api.remove_account(bad))), Err("invalid_id".to_string()));
        assert_eq!(run(Box::pin(api.create_demo_account("", "key"))), Err("invalid_input".to_string()));
        assert_eq!(run(Box::pin(api.create_demo_account("Work", " "))), Err("invalid_input".to_string()));
        // valid input does reach the network
        assert_eq!(run(Box::pin(api.refresh_account("3f2a", "2026-11", "key"))), Err("unreachable".to_string()));
    }

    #[test]
    fn changes_carry_csrf_and_never_the_bearer() {
        let api = Api::new("http://127.0.0.1:9").unwrap();
        for (method, path) in [(Method::POST, "/calendar/months/2026-11/refresh"), (Method::PATCH, "/x"), (Method::DELETE, "/y")] {
            let r = api.req(method, path).build().unwrap();
            assert_eq!(r.headers().get(CSRF_HEADER).unwrap(), "1");
            assert!(r.headers().get(header::AUTHORIZATION).is_none());
        }
    }

    // --- the real request path: send() reads at most MAX_ERROR_BODY bytes of an error body ---

    /// Serve each `(status, body)` once, in order, on a loopback port; return that port.
    fn serve(responses: Vec<(u16, Vec<u8>)>) -> u16 {
        use std::io::{Read, Write};
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        std::thread::spawn(move || {
            for (status, body) in responses {
                let Ok((mut conn, _)) = listener.accept() else { return };
                let mut buf = [0u8; 4096];
                let _ = conn.read(&mut buf);
                let head = format!(
                    "HTTP/1.1 {status} X\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
                    body.len()
                );
                let _ = conn.write_all(head.as_bytes());
                let _ = conn.write_all(&body);
            }
        });
        port
    }

    #[test]
    fn real_error_responses_give_a_listed_code_or_the_status_and_nothing_else() {
        let long = format!(r#"{{"detail":"store_unavailable","pad":"{}"}}"#, "a".repeat(100_000)).into_bytes();
        let port = serve(vec![
            (409, body("store_unavailable")),
            (409, body("rate limit exceeded")),
            (401, body("store_unavailable")),
            (500, body("store_unavailable")),
            (409, long),
        ]);
        let api = Api::new(&format!("http://127.0.0.1:{port}")).unwrap();
        let get = || tauri::async_runtime::block_on(api.calendar_accounts());
        assert_eq!(get(), Err("store_unavailable".to_string())); // a listed code passes
        assert_eq!(get(), Err("http_409".to_string())); // free text does not
        assert_eq!(get(), Err("unauthorized".to_string())); // a 401 never carries a code
        assert_eq!(get(), Err("http_500".to_string())); // nor does a 500
        assert_eq!(get(), Err("http_409".to_string())); // an oversized body is cut, so it is ignored
    }
}
