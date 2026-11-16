//! Reads the few settings the desktop needs from the repo's `.env`: `OWNER_API_TOKEN`.
//!
//! Only that key and the non-secret `SIVART_API_URL`, `SIVART_APPROVED_ROOTS`, `REPO_ROOTS` and `SIVART_CONTEXT_FILES` are ever read. The token stays in Rust: it is
//! used to sign in and dropped, never sent to the web view, logged or returned. Other secrets in
//! the file (model API keys and so on) belong to the API and worker, which read `.env` themselves.

use serde::Serialize;
use std::path::{Path, PathBuf};

const MAX_ENV_BYTES: u64 = 256 * 1024;
const MAX_DEPTH: usize = 8;
pub const TOKEN_KEY: &str = "OWNER_API_TOKEN";
pub const URL_KEY: &str = "SIVART_API_URL";
const ROOTS_KEY: &str = "SIVART_APPROVED_ROOTS";
const REPO_ROOTS_KEY: &str = "REPO_ROOTS";
const CONTEXT_KEY: &str = "SIVART_CONTEXT_FILES";

/// What the UI may know: whether a token is available and which file it would come from, plus the
/// API address in use and where it came from. The path and address are not secret; the token is
/// never included. `api_base` is None when the configured address was refused (not plain http to
/// this machine), so a refused value, which might carry credentials, is never echoed.
#[derive(Debug, Serialize, PartialEq)]
pub struct EnvStatus {
    pub found: bool,
    pub has_token: bool,
    pub path: Option<String>,
    pub api_base: Option<String>,
    pub api_source: &'static str,
}

/// The API address the app will use and which setting supplied it.
#[derive(Debug, PartialEq)]
pub struct ApiTarget {
    pub base: Option<String>,
    pub source: &'static str,
}

/// The value of `key` in dotenv-style text. Handles `export `, quotes, CRLF, comments and blank
/// values; a key that merely starts with `key` (OWNER_API_TOKEN_OLD) does not match. When a key
/// repeats, the last non-empty value wins, as it does for the API.
pub fn parse_value(text: &str, key: &str) -> Option<String> {
    let mut found = None;
    for raw in text.lines() {
        let line = raw.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let line = line.strip_prefix("export ").map_or(line, str::trim_start);
        let Some((k, v)) = line.split_once('=') else { continue };
        if k.trim() != key {
            continue;
        }
        let v = v.trim();
        let value = match v.chars().next() {
            Some(q @ ('"' | '\'')) => v[1..].split_once(q).map_or(&v[1..], |(inner, _)| inner),
            // unquoted: an inline comment starts at whitespace followed by '#'
            _ => v.split(" #").next().unwrap_or(v).trim_end(),
        };
        if !value.is_empty() {
            found = Some(value.to_string());
        }
    }
    found
}

/// The nearest `.env` beside a `pyproject.toml`, searching `start` and its parents. Requiring the
/// project marker stops the search wandering into some unrelated `.env` higher up the disk.
pub fn find_env_file(start: &Path) -> Option<PathBuf> {
    start.ancestors().take(MAX_DEPTH).find_map(|dir| {
        let candidate = dir.join(".env");
        let is_plain_file = std::fs::symlink_metadata(&candidate).is_ok_and(|m| m.is_file());
        (is_plain_file && dir.join("pyproject.toml").is_file()).then_some(candidate)
    })
}

/// SIVART_ENV_FILE if set, else a search from the working directory, then from the executable's.
pub fn env_file() -> Option<PathBuf> {
    if let Some(explicit) = std::env::var_os("SIVART_ENV_FILE") {
        let p = PathBuf::from(explicit);
        return std::fs::symlink_metadata(&p).is_ok_and(|m| m.is_file()).then_some(p);
    }
    let from_cwd = std::env::current_dir().ok().and_then(|d| find_env_file(&d));
    from_cwd.or_else(|| {
        std::env::current_exe()
            .ok()
            .and_then(|e| e.parent().and_then(find_env_file))
    })
}

/// Read one key from `path`. Errors are short reason codes, never file contents.
pub fn read_key(path: &Path, key: &str) -> Result<Option<String>, &'static str> {
    let meta = std::fs::metadata(path).map_err(|_| "env_unreadable")?;
    if meta.len() > MAX_ENV_BYTES {
        return Err("env_too_large");
    }
    let text = std::fs::read_to_string(path).map_err(|_| "env_unreadable")?;
    Ok(parse_value(&text, key))
}

pub fn status() -> EnvStatus {
    let target = api_target();
    match env_file() {
        None => EnvStatus {
            found: false,
            has_token: false,
            path: None,
            api_base: target.base,
            api_source: target.source,
        },
        Some(p) => EnvStatus {
            found: true,
            has_token: read_key(&p, TOKEN_KEY).ok().flatten().is_some(),
            path: Some(p.display().to_string()),
            api_base: target.base,
            api_source: target.source,
        },
    }
}

/// The owner token from `.env`, for the Rust side only.
pub fn token() -> Result<String, &'static str> {
    let path = env_file().ok_or("env_not_found")?;
    read_key(&path, TOKEN_KEY)?.ok_or("token_missing")
}

/// Pick the API address: a non-empty process-environment value wins, then `.env`, else the
/// default. The base is None if the chosen value is not plain http to this machine.
pub fn resolve_api_target(process: Option<&str>, file: Option<&str>) -> ApiTarget {
    let (raw, source) = match process.filter(|v| !v.is_empty()) {
        Some(v) => (v, "environment"),
        None => match file.filter(|v| !v.is_empty()) {
            Some(v) => (v, ".env"),
            None => (crate::api::DEFAULT_BASE, "default"),
        },
    };
    ApiTarget { base: crate::api::validate_base(raw).ok(), source }
}

/// The API address in use now, with its source. The process environment silently beating `.env`
/// is why the source is reported: a stale shell variable is otherwise invisible.
pub fn api_target() -> ApiTarget {
    let process = std::env::var(URL_KEY).ok();
    let file = env_file().and_then(|p| read_key(&p, URL_KEY).ok().flatten());
    resolve_api_target(process.as_deref(), file.as_deref())
}

/// Context file names to pin (comma list): the process environment wins, then `.env`. Non-secret.
pub fn context_files_value() -> Option<String> {
    std::env::var(CONTEXT_KEY)
        .ok()
        .filter(|v| !v.is_empty())
        .or_else(|| env_file().and_then(|p| read_key(&p, CONTEXT_KEY).ok().flatten()))
}

/// Approved folders from `.env` text: SIVART_APPROVED_ROOTS, else the API's REPO_ROOTS. Both are
/// non-secret path lists.
pub fn roots_from_text(text: &str) -> Option<String> {
    parse_value(text, ROOTS_KEY).or_else(|| parse_value(text, REPO_ROOTS_KEY))
}

/// Approved folders: the process environment wins, then `.env`, so an app started from the Start
/// menu (no environment) still finds the folders the API already trusts.
pub fn approved_roots_value() -> Option<std::ffi::OsString> {
    std::env::var_os(ROOTS_KEY).filter(|v| !v.is_empty()).or_else(|| {
        let path = env_file()?;
        let text = std::fs::read_to_string(path).ok()?;
        roots_from_text(&text).map(Into::into)
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    #[test]
    fn parses_the_forms_dotenv_files_use() {
        let text = "# comment\n\nA=1\nexport OWNER_API_TOKEN = \"abc 123\" # note\nOTHER='x'\r\n";
        assert_eq!(parse_value(text, "OWNER_API_TOKEN").as_deref(), Some("abc 123"));
        assert_eq!(parse_value("OWNER_API_TOKEN=plain # trailing\n", "OWNER_API_TOKEN").as_deref(), Some("plain"));
        assert_eq!(parse_value("OWNER_API_TOKEN='single'\r\n", "OWNER_API_TOKEN").as_deref(), Some("single"));
        assert_eq!(parse_value("OWNER_API_TOKEN=a=b==\n", "OWNER_API_TOKEN").as_deref(), Some("a=b=="));
    }

    #[test]
    fn roots_prefer_the_approved_key_then_fall_back_to_repo_roots() {
        let both = "REPO_ROOTS=/r
SIVART_APPROVED_ROOTS=/a
";
        assert_eq!(roots_from_text(both).as_deref(), Some("/a"));
        assert_eq!(roots_from_text("REPO_ROOTS=/r
").as_deref(), Some("/r"));
        assert_eq!(roots_from_text("OTHER=1
"), None);
    }

    #[test]
    fn a_repeated_key_takes_the_last_non_empty_value() {
        assert_eq!(parse_value("OWNER_API_TOKEN=\nOWNER_API_TOKEN=real\n", "OWNER_API_TOKEN").as_deref(), Some("real"));
        assert_eq!(parse_value("OWNER_API_TOKEN=old\nOWNER_API_TOKEN=new\n", "OWNER_API_TOKEN").as_deref(), Some("new"));
        assert_eq!(parse_value("OWNER_API_TOKEN=real\nOWNER_API_TOKEN=\n", "OWNER_API_TOKEN").as_deref(), Some("real"));
        assert_eq!(parse_value("SIVART_API_URL=http://a\nSIVART_API_URL=http://b\n", URL_KEY).as_deref(), Some("http://b"));
    }

    #[test]
    fn rejects_lookalikes_blanks_and_comments() {
        assert_eq!(parse_value("OWNER_API_TOKEN_OLD=zzz\n", "OWNER_API_TOKEN"), None);
        assert_eq!(parse_value("XOWNER_API_TOKEN=zzz\n", "OWNER_API_TOKEN"), None);
        assert_eq!(parse_value("OWNER_API_TOKEN=\n", "OWNER_API_TOKEN"), None);
        assert_eq!(parse_value("OWNER_API_TOKEN=\"\"\n", "OWNER_API_TOKEN"), None);
        assert_eq!(parse_value("# OWNER_API_TOKEN=secret\n", "OWNER_API_TOKEN"), None);
        assert_eq!(parse_value("", "OWNER_API_TOKEN"), None);
    }

    fn scratch(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("sivart-env-{}-{name}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn finds_the_env_beside_the_project_marker_from_a_nested_folder() {
        let root = scratch("find");
        fs::write(root.join("pyproject.toml"), "").unwrap();
        fs::write(root.join(".env"), "OWNER_API_TOKEN=t\n").unwrap();
        let nested = root.join("apps").join("desktop").join("src-tauri");
        fs::create_dir_all(&nested).unwrap();
        assert_eq!(find_env_file(&nested), Some(root.join(".env")));
        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn ignores_an_env_with_no_project_marker() {
        let root = scratch("nomarker");
        fs::write(root.join(".env"), "OWNER_API_TOKEN=t\n").unwrap();
        assert_eq!(find_env_file(&root), None);
        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn read_key_gives_codes_not_contents() {
        let root = scratch("read");
        let file = root.join(".env");
        fs::write(&file, "OWNER_API_TOKEN=secret-value\nOTHER_KEY=also-secret\n").unwrap();
        assert_eq!(read_key(&file, TOKEN_KEY), Ok(Some("secret-value".into())));
        assert_eq!(read_key(&file, "MISSING"), Ok(None));
        assert_eq!(read_key(&root.join("nope"), TOKEN_KEY), Err("env_unreadable"));
        fs::write(&file, "A=".to_string() + &"x".repeat(300_000)).unwrap();
        assert_eq!(read_key(&file, TOKEN_KEY), Err("env_too_large"));
        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn status_never_contains_the_token() {
        let s = EnvStatus {
            found: true,
            has_token: true,
            path: Some("F:/x/.env".into()),
            api_base: Some("http://127.0.0.1:8000".into()),
            api_source: "default",
        };
        let shown = format!("{s:?}");
        assert!(!shown.contains("secret"));
        assert_eq!(serde_json::to_value(&s).unwrap()["has_token"], true);
    }

    #[test]
    fn the_process_environment_beats_the_env_file_and_says_so() {
        let t = resolve_api_target(Some("http://127.0.0.1:9000"), Some("http://127.0.0.1:8000"));
        assert_eq!(t.base.as_deref(), Some("http://127.0.0.1:9000"));
        assert_eq!(t.source, "environment");
    }

    #[test]
    fn an_empty_environment_value_falls_through_to_the_env_file() {
        let t = resolve_api_target(Some(""), Some("http://localhost:8123/"));
        assert_eq!(t.base.as_deref(), Some("http://localhost:8123"));
        assert_eq!(t.source, ".env");
    }

    #[test]
    fn with_nothing_set_the_default_is_used_and_labelled() {
        let t = resolve_api_target(None, None);
        assert_eq!(t.base.as_deref(), Some(crate::api::DEFAULT_BASE));
        assert_eq!(t.source, "default");
    }

    #[test]
    fn an_address_the_app_would_refuse_is_never_shown() {
        // The middle address is a deliberate fake, to prove credentials are never echoed.
        let bad_addresses = [
            "https://127.0.0.1:8000",
            "http://user:pw@127.0.0.1:8000", // pragma: allowlist secret
            "http://example.com",
        ];
        for bad in bad_addresses {
            let t = resolve_api_target(Some(bad), None);
            assert_eq!(t.base, None, "{bad}");
            assert_eq!(t.source, "environment");
        }
    }
}
