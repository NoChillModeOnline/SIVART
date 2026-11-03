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
            Ok(resp)
        } else {
            Err(status_reason(resp.status().as_u16()))
        }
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
        let verb = if approve { "approve" } else { "deny" };
        Self::send(self.req(Method::POST, &format!("/approvals/{id}/{verb}")), Self::SHORT)
            .await
            .map(|_| ())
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
    fn ids_cannot_escape_the_path() {
        assert!(is_id("3f2a9c1e-0000-4000-8000-123456789abc"));
        for bad in ["", "../x", "a/b", "a?b", "a b", "zz", &"a".repeat(65)] {
            assert!(!is_id(bad), "{bad}");
        }
    }

    #[test]
    fn reasons_never_carry_bodies() {
        assert_eq!(status_reason(401), "unauthorized");
        assert_eq!(status_reason(429), "rate_limited");
        assert_eq!(status_reason(500), "http_500");
    }
}
