//! `read_project_context`: reports which pinned context files exist and how big they are.
//! Reads metadata only, never file contents, and only inside approved roots (fail closed).

use crate::model::{ContextFile, ContextManifest};
use std::path::{Path, PathBuf};

pub const PINNED: [&str; 3] = ["CLAUDE.md", "ARCHITECTURE.md", "GEMINI.md"];

/// Approved roots come from SIVART_APPROVED_ROOTS (OS path-list syntax). Unset means none.
pub fn approved_roots() -> Vec<PathBuf> {
    std::env::var_os("SIVART_APPROVED_ROOTS")
        .map(|v| std::env::split_paths(&v).filter_map(|p| p.canonicalize().ok()).collect())
        .unwrap_or_default()
}

pub fn read_context(path: &str, roots: &[PathBuf]) -> Result<ContextManifest, String> {
    let root = Path::new(path)
        .canonicalize()
        .map_err(|_| "path_unreadable".to_string())?;
    if !root.is_dir() {
        return Err("not_a_directory".into());
    }
    if !roots.iter().any(|allowed| root.starts_with(allowed)) {
        return Err("path_denied".into());
    }
    let files = PINNED
        .iter()
        .map(|name| {
            // symlink_metadata: a symlinked context file is reported missing, not followed.
            let meta = std::fs::symlink_metadata(root.join(name))
                .ok()
                .filter(|m| m.is_file());
            let present = meta.is_some();
            let size = meta.map_or(0, |m| m.len());
            ContextFile {
                name: (*name).to_string(),
                present,
                size_bytes: size,
                est_tokens: size / 4,
            }
        })
        .collect();
    Ok(ContextManifest {
        root: root.display().to_string(),
        files,
    })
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
        let m = read_context(dir.to_str().unwrap(), &[dir.clone()]).unwrap();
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
        assert_eq!(read_context(dir.to_str().unwrap(), &[other.clone()]), Err("path_denied".into()));
        assert_eq!(read_context(dir.to_str().unwrap(), &[]), Err("path_denied".into()));
        let _ = fs::remove_dir_all(dir);
        let _ = fs::remove_dir_all(other);
    }

    #[test]
    fn dotdot_cannot_escape_a_root() {
        let dir = scratch("dd");
        let other = scratch("dd-other");
        let sneaky = dir.join("..").join(other.file_name().unwrap());
        assert_eq!(
            read_context(sneaky.to_str().unwrap(), &[dir.clone()]),
            Err("path_denied".into())
        );
        let _ = fs::remove_dir_all(dir);
        let _ = fs::remove_dir_all(other);
    }

    #[test]
    fn missing_path_is_unreadable() {
        assert_eq!(read_context("Z:/definitely/not/here", &[]), Err("path_unreadable".into()));
    }
}
