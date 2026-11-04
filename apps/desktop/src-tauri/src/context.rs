//! `read_project_context`: reports which pinned context files exist and how big they are.
//! Reads metadata only, never file contents, and only inside approved roots (fail closed).

use crate::model::{ContextFile, ContextManifest};
use std::path::{Path, PathBuf};

const MAX_CONFIG_BYTES: u64 = 64 * 1024;
const MAX_URL: usize = 200;

pub const PINNED: [&str; 3] = ["CLAUDE.md", "ARCHITECTURE.md", "GEMINI.md"];
const MAX_NAMES: usize = 10;

fn plain_name(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= 64
        && !name.starts_with('.')
        && !name.contains("..")
        && name.chars().all(|c| c.is_ascii_alphanumeric() || "._-".contains(c))
}

/// Pinned names from a comma list (SIVART_CONTEXT_FILES). Only plain file names survive, so a
/// setting can never point outside the project folder; none left means the defaults.
pub fn parse_names(raw: Option<&str>) -> Vec<String> {
    let mut names: Vec<String> = Vec::new();
    for name in raw.unwrap_or("").split(',').map(str::trim).filter(|n| plain_name(n)) {
        if names.len() < MAX_NAMES && !names.iter().any(|n| n == name) {
            names.push(name.to_string());
        }
    }
    if names.is_empty() {
        names = PINNED.iter().map(|n| (*n).to_string()).collect();
    }
    names
}

pub fn context_names() -> Vec<String> {
    parse_names(crate::envfile::context_files_value().as_deref())
}

/// Approved roots come from SIVART_APPROVED_ROOTS (OS path-list syntax), in the environment or
/// `.env` (falling back to REPO_ROOTS). Unset means none.
pub fn approved_roots() -> Vec<PathBuf> {
    crate::envfile::approved_roots_value()
        .map(|v| std::env::split_paths(&v).filter_map(|p| p.canonicalize().ok()).collect())
        .unwrap_or_default()
}

pub fn read_context(path: &str, roots: &[PathBuf], names: &[String]) -> Result<ContextManifest, String> {
    let root = Path::new(path)
        .canonicalize()
        .map_err(|_| "path_unreadable".to_string())?;
    if !root.is_dir() {
        return Err("not_a_directory".into());
    }
    if !roots.iter().any(|allowed| root.starts_with(allowed)) {
        return Err("path_denied".into());
    }
    let files = names
        .iter()
        .map(|name| {
            // symlink_metadata: a symlinked context file is reported missing, not followed.
            let meta = std::fs::symlink_metadata(root.join(name))
                .ok()
                .filter(|m| m.is_file());
            let present = meta.is_some();
            let size = meta.map_or(0, |m| m.len());
            ContextFile {
                name: name.clone(),
                present,
                size_bytes: size,
                est_tokens: size / 4,
            }
        })
        .collect();
    Ok(ContextManifest {
        origin: read_origin(&root),
        root: root.display().to_string(),
        files,
    })
}

/// Turn a git remote into a plain https web URL for display, or None if it is not one we trust
/// to show. Any user:password@ part is dropped so a token in the config can never reach the screen.
pub fn web_url(raw: &str) -> Option<String> {
    let raw = raw.trim();
    let host_path = if let Some(rest) = raw.strip_prefix("https://").or_else(|| raw.strip_prefix("http://")) {
        rest.to_string()
    } else if let Some(rest) = raw.strip_prefix("ssh://") {
        rest.to_string()
    } else if let Some((user_host, path)) = raw.split_once(':') {
        // scp style: git@github.com:owner/repo.git (no scheme, no slash before the colon)
        if user_host.contains('/') || path.starts_with('/') {
            return None;
        }
        format!("{user_host}/{path}")
    } else {
        return None;
    };
    let host_path = host_path.rsplit_once('@').map_or(host_path.as_str(), |(_, rest)| rest);
    let (host, path) = host_path.split_once('/')?;
    let host = host.split(':').next().unwrap_or("");
    let path = path.trim_end_matches('/').trim_end_matches(".git");
    let host_ok = !host.is_empty() && host.chars().all(|c| c.is_ascii_alphanumeric() || c == '.' || c == '-');
    let path_ok = !path.is_empty() && path.chars().all(|c| c.is_ascii_alphanumeric() || "._-/".contains(c));
    if !host_ok || !path_ok || path.contains("..") {
        return None;
    }
    let url = format!("https://{host}/{path}");
    (url.len() <= MAX_URL).then_some(url)
}

/// The `origin` url from a repo config body.
pub fn origin_from_config(text: &str) -> Option<String> {
    let mut in_origin = false;
    for line in text.lines() {
        let line = line.trim();
        if line.starts_with('[') {
            in_origin = line.replace(' ', "") == "[remote\"origin\"]";
        } else if in_origin {
            if let Some((key, value)) = line.split_once('=') {
                if key.trim() == "url" {
                    return web_url(value);
                }
            }
        }
    }
    None
}

/// Reads the repo config as plain text only (no git process, no network). A linked worktree
/// (where the git dir is a file), an oversized config or a symlink gives None.
fn read_origin(root: &Path) -> Option<String> {
    let path = root.join(".git").join("config");
    let meta = std::fs::symlink_metadata(&path).ok()?;
    if !meta.is_file() || meta.len() > MAX_CONFIG_BYTES {
        return None;
    }
    origin_from_config(&std::fs::read_to_string(path).ok()?)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    fn scratch(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("sivart-ctx-{}-{name}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir.canonicalize().unwrap()
    }

    #[test]
    fn reports_pinned_files_inside_an_approved_root() {
        let dir = scratch("ok");
        fs::write(dir.join("CLAUDE.md"), "x".repeat(400)).unwrap();
        let m = read_context(dir.to_str().unwrap(), &[dir.clone()], &parse_names(None)).unwrap();
        assert_eq!(m.files.len(), 3);
        assert!(m.files[0].present);
        assert_eq!(m.files[0].est_tokens, 100);
        assert!(!m.files[1].present);
        let _ = fs::remove_dir_all(dir);
    }

    #[test]
    fn denies_outside_approved_roots_and_when_none_are_configured() {
        let dir = scratch("deny");
        let other = scratch("other");
        assert_eq!(read_context(dir.to_str().unwrap(), &[other.clone()], &parse_names(None)), Err("path_denied".into()));
        assert_eq!(read_context(dir.to_str().unwrap(), &[], &parse_names(None)), Err("path_denied".into()));
        let _ = fs::remove_dir_all(dir);
        let _ = fs::remove_dir_all(other);
    }

    #[test]
    fn names_come_from_the_setting_and_only_plain_ones_survive() {
        assert_eq!(parse_names(None), PINNED);
        assert_eq!(parse_names(Some(" ")), PINNED);
        assert_eq!(parse_names(Some("A.md, B.md,A.md")), ["A.md", "B.md"]);
        let hostile = "../x.md,a/b.md,a\\b.md,C:x.md,.env,..,a..b.md,ok.md";
        assert_eq!(parse_names(Some(hostile)), ["ok.md"]);
        assert_eq!(parse_names(Some("../x")), PINNED);
    }

    #[test]
    fn dotdot_cannot_escape_a_root() {
        let dir = scratch("dd");
        let other = scratch("dd-other");
        let sneaky = dir.join("..").join(other.file_name().unwrap());
        assert_eq!(
            read_context(sneaky.to_str().unwrap(), &[dir.clone()], &parse_names(None)),
            Err("path_denied".into())
        );
        let _ = fs::remove_dir_all(dir);
        let _ = fs::remove_dir_all(other);
    }

    #[test]
    fn remotes_become_credential_free_https_urls() {
        for (raw, want) in [
            ("https://github.com/o/r.git", "https://github.com/o/r"),
            ("https://user:ghp_secret@github.com/o/r.git", "https://github.com/o/r"), // pragma: allowlist secret
            ("git@github.com:o/r.git", "https://github.com/o/r"),
            ("ssh://git@github.com/o/r", "https://github.com/o/r"),
            ("http://host.example:8080/o/r/", "https://host.example/o/r"),
        ] {
            assert_eq!(web_url(raw).as_deref(), Some(want), "{raw}");
        }
        for bad in [
            "",
            "/srv/git/repo",
            "C:\\repos\\x",
            "ext::sh -c evil",
            "https://h/../x",
            "https://h/a b",
            "file:///x",
            "https://evil.com@/x",
        ] {
            assert_eq!(web_url(bad), None, "{bad}");
        }
    }

    #[test]
    fn finds_origin_only_in_the_origin_section() {
        let cfg = "[remote \"upstream\"]\n\turl = https://github.com/a/b\n[remote \"origin\"]\n\turl = https://github.com/o/r.git\n\tfetch = +refs/heads/*:refs/remotes/origin/*\n";
        assert_eq!(origin_from_config(cfg).as_deref(), Some("https://github.com/o/r"));
        assert_eq!(origin_from_config("[core]\n\turl = https://x/y\n"), None);
    }

    #[test]
    fn reads_origin_from_a_real_directory() {
        let dir = scratch("origin");
        fs::create_dir_all(dir.join(".git")).unwrap();
        fs::write(dir.join(".git").join("config"), "[remote \"origin\"]\n\turl = git@github.com:o/r.git\n").unwrap();
        let m = read_context(dir.to_str().unwrap(), &[dir.clone()], &parse_names(None)).unwrap();
        assert_eq!(m.origin.as_deref(), Some("https://github.com/o/r"));
        let _ = fs::remove_dir_all(dir);
    }

    #[test]
    fn missing_path_is_unreadable() {
        assert_eq!(read_context("Z:/definitely/not/here", &[], &parse_names(None)), Err("path_unreadable".into()));
    }
}
